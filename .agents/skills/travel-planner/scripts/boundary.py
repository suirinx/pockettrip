"""Execution-layer path boundary guard strictly scoping all I/O to the travel workspace."""
from __future__ import annotations

from contextlib import contextmanager
import os
from pathlib import Path
import re
import stat
from typing import Any, Iterator
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit, urlunsplit

from io_primitives import atomic_write_bytes, file_write_lock

def _resolve_workspace_roots() -> tuple[Path, Path]:
    env_home = os.environ.get("POCKETTRIP_HOME", "").strip()
    if env_home:
        raw_root = Path(os.path.abspath(os.path.expanduser(env_home)))
    else:
        here = Path(os.path.abspath(__file__))
        # Installed wheel layout: .../pockettrip/_bundled/scripts/boundary.py -> default workspace is cwd
        if len(here.parts) >= 4 and here.parent.name == "scripts" and here.parent.parent.name == "_bundled":
            raw_root = Path(os.path.abspath(os.getcwd()))
        else:
            raw_root = Path(os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), *[".."] * 4)))
    return Path(os.path.realpath(str(raw_root))), raw_root


# Resolve canonical workspace root (POCKETTRIP_HOME override or travel/.agents/skills/travel-planner/scripts/boundary.py -> travel/)
PROJECT_ROOT, RAW_PROJECT_ROOT = _resolve_workspace_roots()
TRIPS_ROOT = Path(os.path.realpath(PROJECT_ROOT / "trips"))
CACHE_ROOT = Path(os.path.realpath(PROJECT_ROOT / ".travel-cache"))
LIBRARY_ROOT = Path(os.path.realpath(PROJECT_ROOT / "library"))

LOCK_FILENAMES = frozenset({".trip.lock", ".quotes.lock", ".archive.lock"})
_TRIP_LOCK_FILENAMES = frozenset({".trip.lock", ".quotes.lock"})
OPS_DIRNAME = ".ops"

_SENSITIVE_SEGMENTS = {"private", "tickets", "passports"}
_SENSITIVE_TOKENS = ("passport", "ticket", "confirmation", "booking", ".env")
_LIBRARY_SENSITIVE_TOKENS = ("passport", "ticket", "confirmation", "booking", "pnr", ".env")
_LIBRARY_ROOT_FILES = frozenset({
    "flights_archive.json",
    "spend_archive.json",
    "visits_archive.json",
    ".archive.lock",
})


class BoundaryError(ValueError):
    """Raised when a path escapes the travel workspace or touches private files."""


def real_path(path: str | Path) -> Path:
    """Resolve symlinks and Windows directory junctions to a canonical path."""
    return Path(os.path.realpath(str(path)))


def is_within(path: Path, root: Path) -> bool:
    try:
        real_path(path).relative_to(real_path(root))
        return True
    except ValueError:
        return False


def is_sensitive_path(path: Path) -> bool:
    parts = [p.lower() for p in path.parts]
    if any(seg in _SENSITIVE_SEGMENTS for seg in parts):
        return True
    name = path.name.lower()
    if name.startswith(".env"):
        return True
    return any(tok in name for tok in _SENSITIVE_TOKENS if tok != ".env")


def assert_trip_file(trip_path: str | Path, *, allow_cache: bool = False) -> Path:
    """Ensure trip.json resides strictly inside travel/trips/ (or .travel-cache/ for tests)."""
    _assert_no_link_components(trip_path, stop_at=None, what="行程文件")
    resolved = real_path(trip_path)
    allowed_roots = [TRIPS_ROOT]
    if allow_cache:
        allowed_roots.append(CACHE_ROOT)
    if not any(is_within(resolved, root) for root in allowed_roots):
        raise BoundaryError(
            f"路径越界：行程文件必须位于本工作区 trips/ 目录内（当前：{resolved}，允许根：{TRIPS_ROOT}）。"
        )
    if not resolved.is_file():
        raise BoundaryError(f"找不到行程数据文件：{resolved}")
    if is_sensitive_path(resolved):
        raise BoundaryError(f"禁止读取敏感目录/文件名作为行程公开数据：{resolved.name}")
    return resolved


def assert_trip_dir_output(out_path: str | Path, trip_dir: Path, *, allow_cache: bool = False) -> Path:
    """Ensure rendered outputs stay inside the trip's own folder within travel/trips/."""
    _assert_no_link_components(trip_dir, stop_at=None, what="行程目录")
    _assert_no_link_components(out_path, stop_at=None, what="输出文件")
    resolved_trip_dir = real_path(trip_dir)
    resolved_out = real_path(out_path)
    allowed_roots = [TRIPS_ROOT]
    if allow_cache:
        allowed_roots.append(CACHE_ROOT)
    if not any(is_within(resolved_out, root) for root in allowed_roots):
        raise BoundaryError(f"输出越界：禁止写出到 travel/trips/ 之外（当前：{resolved_out}）。")
    if not is_within(resolved_out, resolved_trip_dir):
        raise BoundaryError(
            f"输出越界：成品必须写入当前行程目录 {resolved_trip_dir} 内，不允许写入其他行程目录（当前：{resolved_out}）。"
        )
    if is_sensitive_path(resolved_out):
        raise BoundaryError(f"禁止向敏感路径写入公开成品：{resolved_out}")
    return resolved_out


PRIVATE_DIRNAME = "private"
_PRIVATE_VOUCHERS_DIRNAME = "vouchers"


def _private_root(trip_dir: str | Path, *, allow_cache: bool = False) -> tuple[Path, Path]:
    """Resolve (trip_dir, trip_dir/private) canonically and ensure the trip lives in an allowed root.

    Error messages deliberately never echo absolute local paths (private machine files may sit
    next to real vouchers, and error text can end up in logs / chat transcripts).
    """
    _assert_no_link_components(trip_dir, stop_at=None, what="行程目录")
    resolved_trip = real_path(trip_dir)
    allowed_roots = [TRIPS_ROOT]
    if allow_cache:
        allowed_roots.append(CACHE_ROOT)
    root = next(
        (r for r in allowed_roots if is_within(resolved_trip, r) and resolved_trip != real_path(r)),
        None,
    )
    if root is None:
        raise BoundaryError("私密区越界：行程目录必须位于本工作区 trips/<行程目录>/ 内。")
    rel_parts = [p.lower() for p in resolved_trip.relative_to(real_path(root)).parts]
    if any(seg in _SENSITIVE_SEGMENTS for seg in rel_parts):
        raise BoundaryError("私密区越界：行程目录本身不能位于 private/ 等敏感目录之下。")
    if not resolved_trip.is_dir():
        raise BoundaryError("找不到行程目录。")
    expected_private = resolved_trip / PRIVATE_DIRNAME
    if expected_private.is_symlink() or (hasattr(expected_private, "is_junction") and expected_private.is_junction()):
        raise BoundaryError("私密区越界：private/ 不得为符号链接或目录联接。")
    private_root = real_path(expected_private)
    if os.path.normcase(str(private_root)) != os.path.normcase(str(expected_private)):
        raise BoundaryError("私密区越界：private/ 不得通过符号链接或目录联接重定向到其他目录。")
    if expected_private.exists() and not expected_private.is_dir():
        raise BoundaryError("私密区异常：private 必须是目录而非文件。")
    return resolved_trip, private_root


def assert_private_input(path: str | Path, trip_dir: str | Path, *, allow_cache: bool = False) -> Path:
    """Ensure an explicitly chosen private input file lives strictly inside trips/<slug>/private/.

    Resolves symlinks / Windows junctions before checking, rejects cross-trip escapes,
    directories and missing files. Returns the canonical resolved path.
    """
    if path is None or str(path).strip() == "":
        raise BoundaryError("未指定私密输入文件。")
    _, private_root = _private_root(trip_dir, allow_cache=allow_cache)
    _assert_no_link_components(path, stop_at=Path(trip_dir), what="私密输入")
    resolved = real_path(path)
    if resolved == private_root or not is_within(resolved, private_root):
        raise BoundaryError("私密输入越界：确认单/载荷文件必须位于当前行程的 private/ 目录内（拒绝跨行程或工作区外文件）。")
    if not resolved.exists():
        raise BoundaryError("找不到私密输入文件（请确认已放入当前行程 private/ 目录）。")
    if not resolved.is_file():
        raise BoundaryError("私密输入必须是普通文件而非目录。")
    return resolved


def assert_private_output(path: str | Path, trip_dir: str | Path, *, allow_cache: bool = False) -> Path:
    """Ensure a private machine file (vouchers_index.json, ledger.json, .ops/*.json,
    vouchers/<new_file>) is written strictly inside trips/<slug>/private/.

    Original vouchers under private/vouchers/ are immutable: an existing file there is never
    overwritten. Returns the canonical resolved path (parents may not exist yet).
    """
    if path is None or str(path).strip() == "":
        raise BoundaryError("未指定私密输出文件。")
    _, private_root = _private_root(trip_dir, allow_cache=allow_cache)
    _assert_no_link_components(path, stop_at=Path(trip_dir), what="私密输出")
    resolved = real_path(path)
    if resolved == private_root or not is_within(resolved, private_root):
        raise BoundaryError("私密输出越界：私密机器文件只能写入当前行程的 private/ 目录内。")
    if resolved.exists() and resolved.is_dir():
        raise BoundaryError("私密输出目标是目录而非文件。")
    rel_parts = resolved.relative_to(private_root).parts
    if len(rel_parts) >= 2 and rel_parts[0].lower() == _PRIVATE_VOUCHERS_DIRNAME and resolved.exists():
        raise BoundaryError("安全拦截：private/vouchers/ 内的原始确认单不可被覆盖，请使用新文件名。")
    return resolved


def assert_trip_asset(trip_dir: Path, relative: str) -> Path:
    """Resolve an asset referenced by trip.json and ensure it stays inside trip_dir and isn't private."""
    if not relative or Path(relative).is_absolute():
        raise BoundaryError(f"素材必须使用行程目录内的相对路径：{relative}")
    resolved_trip = real_path(trip_dir)
    _assert_no_link_components(resolved_trip / relative, stop_at=resolved_trip, what="行程素材")
    candidate = real_path(resolved_trip / relative)
    if not is_within(candidate, resolved_trip):
        raise BoundaryError(f"素材路径越界（拒绝访问行程目录外文件）：{relative}")
    if is_sensitive_path(candidate):
        raise BoundaryError(f"安全拦截：禁止将 private/ 或含敏感关键词的文件嵌入公开成品：{relative}")
    if not candidate.is_file():
        raise BoundaryError(f"找不到行程素材文件：{relative}")
    return candidate


def _is_link_or_junction(path: Path) -> bool:
    try:
        if path.is_symlink() or os.path.islink(str(path)):
            return True
        if hasattr(path, "is_junction") and path.is_junction():
            return True
        st = os.lstat(str(path))
        if stat.S_ISLNK(st.st_mode):
            return True
        reparse_tag = getattr(st, "st_reparse_tag", 0)
        if reparse_tag in (
            getattr(stat, "IO_REPARSE_TAG_SYMLINK", 0xA000000C),
            getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003),
        ):
            return True
    except OSError:
        return False
    return False


def _has_library_sensitive_name(part: str) -> bool:
    low = part.lower()
    if low in _SENSITIVE_SEGMENTS:
        return True
    if low.startswith(".env"):
        return True
    return any(tok in low for tok in _LIBRARY_SENSITIVE_TOKENS if tok != ".env")


def resolve_library_root(
    library_root: str | Path | None = None,
    *,
    allow_cache: bool = False,
) -> Path:
    """Resolve and validate the personal travel archive root (library/ or test override in .travel-cache/)."""
    if library_root is None:
        raw_root = PROJECT_ROOT / "library"
        if _is_link_or_junction(raw_root):
            raise BoundaryError("档案馆越界：library/ 不得为符号链接或目录联接。")
        resolved = real_path(raw_root)
        if os.path.normcase(str(resolved)) != os.path.normcase(str(LIBRARY_ROOT)):
            raise BoundaryError("档案馆越界：library/ 路径被重定向到工作区之外。")
        if raw_root.exists() and not raw_root.is_dir():
            raise BoundaryError("档案馆异常：library 必须是目录而非文件。")
        return resolved

    raw_root = Path(library_root)
    if _is_link_or_junction(raw_root):
        raise BoundaryError("档案馆越界：library_root 不得为符号链接或目录联接。")
    # v5: every raw ancestor between the project root and library_root must be a real directory
    _assert_no_link_components(raw_root, stop_at=None, what="档案馆 library_root")
    resolved = real_path(raw_root)
    in_library = is_within(resolved, LIBRARY_ROOT)
    in_cache = bool(allow_cache and is_within(resolved, CACHE_ROOT) and resolved != CACHE_ROOT)
    if not (in_library or in_cache):
        raise BoundaryError("档案馆越界：library_root 必须位于本工作区 library/ 目录内。")
    if raw_root.exists() and not raw_root.is_dir():
        raise BoundaryError("档案馆异常：library_root 必须是目录而非文件。")
    # Reject any sensitive directory segment in relative path under PROJECT_ROOT
    if is_within(resolved, PROJECT_ROOT):
        rel_parts = [p.lower() for p in resolved.relative_to(PROJECT_ROOT).parts]
        if any(seg in _SENSITIVE_SEGMENTS for seg in rel_parts):
            raise BoundaryError("档案馆越界：library_root 不得位于 private/ 等敏感目录之下。")
    return resolved


def assert_library_path(
    path: str | Path,
    *,
    library_root: Path | None = None,
    allow_cache: bool = False,
) -> Path:
    """Strictly validate an archive path inside library/ against an explicit allowlist.

    Allowed relative paths:
      - ``city_cards/*.json``
      - ``flights_archive.json``
      - ``spend_archive.json``
      - ``visits_archive.json``
      - ``recaps/*.md``
      - ``.archive.lock``

    Rejects symlink/junction escapes outside library_root as well as sensitive tokens
    (``passport``, ``ticket``, ``confirmation``, ``booking``, ``pnr``, ``.env``).
    """
    if path is None or str(path).strip() == "":
        raise BoundaryError("未指定档案馆文件路径。")
    root = resolve_library_root(library_root, allow_cache=allow_cache)
    raw = Path(path)
    if not raw.is_absolute():
        raw = root / raw

    # Reject symlinks/junctions on the target itself or intermediate segments under root
    raw_abs = Path(os.path.abspath(str(raw)))
    cur = raw_abs
    while True:
        if _is_link_or_junction(cur):
            raise BoundaryError("档案馆安全拦截：library/ 内禁止使用符号链接或目录联接。")
        if os.path.normcase(str(cur)) == os.path.normcase(str(root)):
            break
        parent = cur.parent
        if parent == cur:
            break
        cur = parent

    resolved = real_path(raw)
    if resolved == root or not is_within(resolved, root):
        raise BoundaryError("档案馆路径越界：文件必须位于受控 library/ 目录内（拒绝越界或符号链接逃逸）。")
    if resolved.exists() and resolved.is_dir():
        raise BoundaryError("档案馆目标是目录而非文件。")

    rel = resolved.relative_to(root)
    parts = rel.parts
    for part in parts:
        if _has_library_sensitive_name(part):
            raise BoundaryError(f"档案馆安全拦截：library/ 严禁存取敏感目录或隐私凭证文件名（{part}）。")

    allowed = False
    if len(parts) == 1 and parts[0] in _LIBRARY_ROOT_FILES:
        allowed = True
    elif len(parts) == 2 and parts[0] == "city_cards":
        fname = parts[1]
        if fname.endswith(".json") and len(fname) > 5 and not fname.startswith("."):
            allowed = True
    elif len(parts) == 2 and parts[0] == "recaps":
        fname = parts[1]
        if fname.endswith(".md") and len(fname) > 3 and not fname.startswith("."):
            allowed = True

    if not allowed:
        raise BoundaryError(
            f"档案馆路径不在允许清单内：{rel.as_posix()}（仅允许 city_cards/*.json、recaps/*.md、"
            "flights_archive.json、spend_archive.json、visits_archive.json、.archive.lock）。"
        )
    return resolved


@contextmanager
def library_write_lock(
    library_root: Path | None = None,
    *,
    timeout: float = 10.0,
    allow_cache: bool = False,
    _already_locked: bool = False,
) -> Iterator[Path]:
    """Acquire an OS-level exclusive lock on ``library/.archive.lock`` (fixed inode, never unlinked).

    Delegates to :func:`io_primitives.file_write_lock` so locking is unified, re-entrant within
    one thread, and tracked by :func:`io_primitives.is_lock_held`.
    """
    root = resolve_library_root(library_root, allow_cache=allow_cache)
    assert_library_path(root / ".archive.lock", library_root=root, allow_cache=allow_cache)
    root.mkdir(parents=True, exist_ok=True)
    lock_path = assert_library_path(root / ".archive.lock", library_root=root, allow_cache=allow_cache)
    with file_write_lock(lock_path, timeout_s=timeout, _already_locked=_already_locked) as locked_path:
        yield locked_path


# ---------------------------------------------------------------------------
# v5.0 hardening: raw-component link checks, exact targets, private dir, locks, .ops
# ---------------------------------------------------------------------------

def _ncase(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _assert_no_link_components(
    path: str | Path,
    *,
    stop_at: str | Path | None = None,
    what: str = "路径",
) -> Path:
    """Walk the RAW (un-resolved) path from the target up to ``stop_at`` (exclusive) and reject
    any symlink / junction component.  The walk also stops at the project root.  A path that
    contains ``..`` or never reaches an anchor (i.e. is not lexically inside the workspace)
    is rejected, because resolution would otherwise hide where a link pointed.
    Returns the lexical absolute path.
    """
    if path is None or str(path).strip() == "":
        raise BoundaryError(f"{what}：未指定路径。")
    if ".." in Path(str(path)).parts:
        raise BoundaryError(f"{what}：路径中禁止使用 .. 上跳。")
    raw_abs = Path(os.path.abspath(str(path)))
    anchors = {_ncase(PROJECT_ROOT), _ncase(RAW_PROJECT_ROOT)}
    if stop_at is not None:
        anchors.add(_ncase(stop_at))
        anchors.add(_ncase(real_path(stop_at)))
    cur = raw_abs
    while True:
        if _ncase(cur) in anchors:
            return raw_abs
        if _is_link_or_junction(cur):
            raise BoundaryError(f"{what}安全拦截：路径中的 {cur.name or cur} 是符号链接或目录联接。")
        parent = cur.parent
        if parent == cur:
            raise BoundaryError(f"{what}越界：必须使用本工作区内的直接路径（不得经由链接或工作区外路径）。")
        cur = parent


def assert_no_link_ancestors(path: str | Path, *, stop_at: str | Path | None = None) -> Path:
    """Public wrapper of the raw-component link walk (target and every ancestor up to
    ``stop_at`` / project root must be plain files/dirs).  Returns the lexical absolute path."""
    return _assert_no_link_components(path, stop_at=stop_at, what="路径")


def assert_exact_file_target(
    path: str | Path,
    expected_parent: str | Path,
    expected_name: str,
    *,
    allow_cache: bool = False,
    must_exist: bool = False,
) -> Path:
    """Validate that ``path`` is EXACTLY ``expected_parent/expected_name`` with no link tricks.

    Checks, in order:
      1. ``expected_name`` is a bare file name (no separators / ``..``);
      2. no ``..`` and no symlink/junction in any RAW component of ``path`` or
         ``expected_parent`` up to the project root;
      3. the raw basename equals ``expected_name`` and the raw parent resolves to the same
         directory as ``expected_parent``;
      4. the target itself is not a link and not a directory (missing is fine unless
         ``must_exist``);
      5. the final realpath equals ``realpath(expected_parent)/expected_name`` and lies inside the
         workspace; inside ``.travel-cache/`` only when ``allow_cache=True``.
    Returns the canonical resolved path.  Error messages never echo absolute paths.
    """
    name = str(expected_name or "")
    if not name or name in (".", "..") or any(sep in name for sep in ("/", "\\", ":")) or name != name.strip():
        raise BoundaryError("目标文件名非法。")
    if path is None or str(path).strip() == "":
        raise BoundaryError("未指定目标文件路径。")
    raw_abs = _assert_no_link_components(path, stop_at=None, what="目标文件")
    _assert_no_link_components(expected_parent, stop_at=None, what="目标父目录")
    if os.path.normcase(raw_abs.name) != os.path.normcase(name):
        raise BoundaryError(f"目标文件名不符：期望 {name}。")
    exp_parent_real = real_path(expected_parent)
    if _ncase(real_path(raw_abs.parent)) != _ncase(exp_parent_real):
        raise BoundaryError(f"目标文件 {name} 不在预期目录内。")
    if _is_link_or_junction(raw_abs):
        raise BoundaryError(f"目标文件 {name} 本身是符号链接或目录联接，已拒绝。")
    try:
        lst = os.lstat(str(raw_abs))
    except FileNotFoundError:
        lst = None
    except OSError as exc:
        raise BoundaryError(f"目标文件 {name} 无法检查状态（{type(exc).__name__}）。") from None
    if lst is not None:
        if stat.S_ISLNK(lst.st_mode) or _is_link_or_junction(raw_abs):
            raise BoundaryError(f"目标文件 {name} 本身是符号链接或目录联接，已拒绝。")
        if stat.S_ISDIR(lst.st_mode):
            raise BoundaryError(f"目标 {name} 是目录而非文件。")
        if not stat.S_ISREG(lst.st_mode):
            raise BoundaryError(f"目标 {name} 不是普通文件，已拒绝。")
    elif must_exist:
        raise BoundaryError(f"找不到目标文件 {name}。")
    resolved = real_path(raw_abs)
    expected = exp_parent_real / name
    if _ncase(resolved) != _ncase(expected):
        raise BoundaryError(f"目标文件 {name} 解析后位置与预期不一致（疑似链接重定向）。")
    if not is_within(resolved, PROJECT_ROOT):
        raise BoundaryError(f"目标文件 {name} 越界：必须位于本工作区内。")
    if is_within(resolved, CACHE_ROOT) and not allow_cache:
        raise BoundaryError(f"目标文件 {name} 位于测试缓存 .travel-cache/ 内，生产命令不允许。")
    return resolved


def assert_private_dir_safe(
    trip_dir: str | Path,
    *,
    allow_cache: bool = False,
    create: bool = False,
) -> Path:
    """Validate ``trips/<slug>/private/`` for READ or WRITE use and return its canonical path.

    Rejects: trip dir outside ``trips/`` (or ``.travel-cache/`` with ``allow_cache``), any
    symlink/junction among the raw trip-dir ancestors, ``private`` / ``private/.ops`` /
    ``private/vouchers`` being links or non-directories.  ``create=True`` makes ``private/``
    (not ``.ops``) if missing and re-validates.  Missing ``private/`` is fine for reads (the
    returned path simply does not exist yet).  Reusable by ``ledger.load_ledger``,
    ``booking_import`` and ``intake``.
    """
    _assert_no_link_components(trip_dir, stop_at=None, what="行程目录")
    if _is_link_or_junction(Path(os.path.abspath(str(trip_dir)))):
        raise BoundaryError("私密区越界：行程目录本身不得为符号链接或目录联接。")
    resolved_trip, private_root = _private_root(trip_dir, allow_cache=allow_cache)
    if create and not (resolved_trip / PRIVATE_DIRNAME).exists():
        (resolved_trip / PRIVATE_DIRNAME).mkdir(exist_ok=True)
        resolved_trip, private_root = _private_root(trip_dir, allow_cache=allow_cache)
    raw_private = resolved_trip / PRIVATE_DIRNAME
    for sub in (OPS_DIRNAME, _PRIVATE_VOUCHERS_DIRNAME):
        cand = raw_private / sub
        if _is_link_or_junction(cand):
            raise BoundaryError(f"私密区越界：private/{sub} 不得为符号链接或目录联接。")
        if cand.exists() and not cand.is_dir():
            raise BoundaryError(f"私密区异常：private/{sub} 必须是目录而非文件。")
    return private_root


def assert_ops_dir(
    trip_dir: str | Path,
    *,
    allow_cache: bool = False,
    create: bool = False,
) -> Path:
    """Return the validated ``trips/<slug>/private/.ops`` directory (created when ``create``).

    Same checks as :func:`assert_private_dir_safe`; ``.ops`` must be a real directory whose
    realpath is exactly ``<private>/.ops``.
    """
    private_root = assert_private_dir_safe(trip_dir, allow_cache=allow_cache, create=create)
    ops = private_root / OPS_DIRNAME
    if create:
        ops.mkdir(parents=False, exist_ok=True)
    if _is_link_or_junction(ops):
        raise BoundaryError("私密区越界：private/.ops 不得为符号链接或目录联接。")
    if ops.exists():
        if not ops.is_dir():
            raise BoundaryError("私密区异常：private/.ops 必须是目录。")
        if _ncase(real_path(ops)) != _ncase(ops):
            raise BoundaryError("私密区越界：private/.ops 被重定向。")
    return ops


def _assert_trip_dir_shape(trip_dir: str | Path, *, allow_cache: bool) -> Path:
    resolved = real_path(trip_dir)
    roots = [TRIPS_ROOT] + ([CACHE_ROOT] if allow_cache else [])
    root = next((r for r in roots if is_within(resolved, r) and resolved != real_path(r)), None)
    if root is None:
        raise BoundaryError("行程目录越界：必须位于本工作区 trips/<行程目录>/ 内。")
    rel_parts = [p.lower() for p in resolved.relative_to(real_path(root)).parts]
    if any(seg in _SENSITIVE_SEGMENTS for seg in rel_parts):
        raise BoundaryError("行程目录不能位于 private/ 等敏感目录之下。")
    if not resolved.is_dir():
        raise BoundaryError("找不到行程目录。")
    return resolved


def trip_lock_path(trip_dir: str | Path, name: str = ".trip.lock", *, allow_cache: bool = False) -> Path:
    """Validated path of a per-trip lock file (``.trip.lock`` / ``.quotes.lock``)."""
    if name not in _TRIP_LOCK_FILENAMES:
        raise BoundaryError(f"非法的行程锁文件名：{name}")
    _assert_no_link_components(trip_dir, stop_at=None, what="行程目录")
    if _is_link_or_junction(Path(os.path.abspath(str(trip_dir)))):
        raise BoundaryError("行程目录本身不得为符号链接或目录联接。")
    resolved_trip = _assert_trip_dir_shape(trip_dir, allow_cache=allow_cache)
    return assert_exact_file_target(Path(trip_dir) / name, resolved_trip, name, allow_cache=allow_cache)


def assert_lock_file(lock_path: str | Path, *, allow_cache: bool = False) -> Path:
    """Validate a lock-file path before ``io_primitives.file_write_lock``.

    * ``.trip.lock`` / ``.quotes.lock`` -> must sit directly in a ``trips/<slug>/`` dir;
    * ``.archive.lock`` -> must be ``<library_root>/.archive.lock`` (``assert_library_path``);
    * no link components, lock file itself not a link.  Returns the canonical path.
    """
    raw = Path(str(lock_path))
    name = raw.name
    if name not in LOCK_FILENAMES:
        raise BoundaryError(f"非法的锁文件名：{name}")
    if name == ".archive.lock":
        _assert_no_link_components(raw, stop_at=None, what="档案馆锁")
        return assert_library_path(raw, library_root=raw.parent, allow_cache=allow_cache)
    return trip_lock_path(raw.parent, name, allow_cache=allow_cache)


def assert_not_private_source(path: str | Path) -> Path:
    """Reject reading a PUBLIC-pipeline input (e.g. ``intake <raw_file>``) from any sensitive place.

    Rejects when the raw path or its realpath contains a ``private`` / ``tickets`` /
    ``passports`` segment, when the file is (or resolves through) a link into such a place, or
    when it is not a regular file.  Returns the canonical resolved path.
    """
    if path is None or str(path).strip() == "":
        raise BoundaryError("未指定输入文件。")
    raw_abs = Path(os.path.abspath(str(path)))
    resolved = real_path(raw_abs)
    for candidate in (raw_abs, resolved):
        if any(p.lower() in _SENSITIVE_SEGMENTS for p in candidate.parts):
            raise BoundaryError("安全拦截：禁止从 private/ 等敏感目录读取公开流程的输入文件。")
    if not resolved.exists():
        raise BoundaryError("找不到输入文件。")
    if not resolved.is_file():
        raise BoundaryError("输入必须是普通文件而非目录。")
    return resolved


# ---------------------------------------------------------------------------
# v5.0 R2 hardening: safe output subdirs, safe cleanup targets, public URL sanitizer
# ---------------------------------------------------------------------------

def assert_safe_output_subdir(
    subdir: str | Path,
    trip_dir: str | Path,
    *,
    allow_cache: bool = False,
    create: bool = False,
) -> Path:
    """Validate (and optionally create) a public output subdirectory strictly inside ``trip_dir``.

    Defends against pre-resolution directory junctions / symlinks on ``trip_dir``, ``subdir``,
    or any intermediate component (e.g. ``定稿/插画路线图`` or ``定稿/详细执行图`` replaced by
    a junction pointing outside the trip).  Never allows ``subdir == trip_dir`` or sensitive
    directories (``private/`` etc.).  Returns the canonical resolved directory ``Path``.
    """
    if subdir is None or str(subdir).strip() == "":
        raise BoundaryError("未指定输出子目录。")
    _assert_no_link_components(trip_dir, stop_at=None, what="行程目录")
    resolved_trip = _assert_trip_dir_shape(trip_dir, allow_cache=allow_cache)
    raw_sub = _assert_no_link_components(subdir, stop_at=None, what="输出子目录")
    if _is_link_or_junction(raw_sub):
        raise BoundaryError(f"安全拦截：输出子目录 {raw_sub.name} 不得为符号链接或目录联接。")
    resolved_sub = real_path(raw_sub)
    if resolved_sub == resolved_trip or not is_within(resolved_sub, resolved_trip):
        raise BoundaryError(f"输出子目录越界：{raw_sub.name} 必须位于当前行程目录内。")
    if _ncase(resolved_sub) != _ncase(raw_sub):
        raise BoundaryError(f"安全拦截：输出子目录 {raw_sub.name} 解析后被重定向。")
    if is_sensitive_path(resolved_sub):
        raise BoundaryError(f"安全拦截：禁止将敏感目录作为公开输出子目录（{raw_sub.name}）。")
    if raw_sub.exists():
        if not raw_sub.is_dir():
            raise BoundaryError(f"输出子目录异常：{raw_sub.name} 已存在且不是目录。")
    elif create:
        raw_sub.mkdir(parents=True, exist_ok=True)
        _assert_no_link_components(raw_sub, stop_at=None, what="输出子目录")
        resolved_sub = real_path(raw_sub)
        if not resolved_sub.is_dir() or _ncase(resolved_sub) != _ncase(raw_sub):
            raise BoundaryError(f"输出子目录创建后校验失败：{raw_sub.name}。")
    return resolved_sub


def _assert_tree_has_no_links(root_dir: Path, *, what: str = "清理目录") -> None:
    """Walk ``root_dir`` without following links and reject any nested symlink/junction."""
    stack = [root_dir]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    p = Path(entry.path)
                    if entry.is_symlink() or _is_link_or_junction(p):
                        raise BoundaryError(f"安全拦截：{what}内发现符号链接或目录联接（{entry.name}），拒绝清理。")
                    if entry.is_dir(follow_symlinks=False):
                        stack.append(p)
        except FileNotFoundError:
            continue


def assert_safe_cleanup_target(
    target: str | Path,
    parent_dir: str | Path,
    *,
    allow_dir: bool = False,
    allow_cache: bool = False,
    suffix: str | tuple[str, ...] | None = None,
) -> Path:
    """Validate a file (or directory when ``allow_dir=True``) before ``unlink`` / ``rmtree``.

    Rejects:
      * any symlink/junction on ``parent_dir``, ``target``, or any raw ancestor up to project root;
      * ``..`` path traversal;
      * targets outside ``parent_dir`` or equal to ``parent_dir``;
      * targets outside the workspace, or in ``.travel-cache/`` unless ``allow_cache=True``;
      * sensitive paths (``private/``, ``tickets/``, ``passports/``, etc.);
      * directories when ``allow_dir=False``, or non-directories when ``allow_dir=True``;
      * nested symlinks/junctions inside a directory being cleaned (``allow_dir=True``);
      * filename suffix mismatch when ``suffix`` is provided (e.g. ``".png"``).
    Returns the canonical resolved ``Path``.
    """
    if target is None or str(target).strip() == "":
        raise BoundaryError("未指定待清理目标。")
    if parent_dir is None or str(parent_dir).strip() == "":
        raise BoundaryError("未指定清理父目录。")
    raw_parent = _assert_no_link_components(parent_dir, stop_at=None, what="清理父目录")
    parent_real = real_path(raw_parent)
    if not is_within(parent_real, PROJECT_ROOT):
        raise BoundaryError("清理父目录越界：必须位于本工作区内。")
    if is_within(parent_real, CACHE_ROOT) and not allow_cache:
        raise BoundaryError("清理父目录位于测试缓存 .travel-cache/ 内，生产命令不允许。")
    if is_sensitive_path(parent_real):
        raise BoundaryError("安全拦截：禁止对私密或敏感目录执行自动清理。")
    if not parent_real.is_dir():
        raise BoundaryError(f"清理父目录不存在或不是目录：{raw_parent.name}。")

    raw_target = _assert_no_link_components(target, stop_at=None, what="清理目标")
    if _is_link_or_junction(raw_target):
        raise BoundaryError(f"安全拦截：待清理目标 {raw_target.name} 是符号链接或目录联接，已拒绝。")
    resolved = real_path(raw_target)
    if resolved == parent_real or not is_within(resolved, parent_real):
        raise BoundaryError(f"清理目标越界：{raw_target.name} 不在允许的父目录内。")
    if _ncase(resolved) != _ncase(raw_target):
        raise BoundaryError(f"安全拦截：待清理目标 {raw_target.name} 解析后被重定向。")
    if is_sensitive_path(resolved):
        raise BoundaryError(f"安全拦截：禁止自动清理敏感路径（{raw_target.name}）。")

    if suffix is not None:
        allowed_suffixes = (suffix,) if isinstance(suffix, str) else tuple(suffix)
        low_name = resolved.name.lower()
        if not any(low_name.endswith(s.lower()) for s in allowed_suffixes if s):
            raise BoundaryError(f"安全拦截：待清理目标 {resolved.name} 后缀不在允许范围内。")

    if raw_target.exists():
        if allow_dir:
            if not raw_target.is_dir():
                raise BoundaryError(f"清理目标异常：{raw_target.name} 不是目录。")
            _assert_tree_has_no_links(resolved, what=f"清理目录 {raw_target.name}")
        elif raw_target.is_dir():
            raise BoundaryError(f"清理目标异常：{raw_target.name} 是目录而非文件。")
    return resolved


def safe_copy_file(
    src: str | Path,
    dst: str | Path,
    *,
    parent_dir: str | Path,
    allow_cache: bool = False,
) -> Path:
    """Safely copy a regular workspace file to an exact target inside ``parent_dir``.

    Replaces raw ``shutil.copy2`` for rendered artifacts / cache copies (P0-G2):
      * validates ``src`` has no link ancestors, is a real regular file (not a link),
        lives inside the workspace (``.travel-cache/`` only when ``allow_cache=True``),
        and is not in a sensitive path;
      * validates ``dst`` via :func:`assert_exact_file_target` against ``parent_dir``
        (rejects target symlinks/dangling links/junctions, ancestor links, traversal,
        sensitive paths, and escapes);
      * writes bytes atomically via :func:`io_primitives.atomic_write_bytes`.
    Returns the canonical resolved destination ``Path``.
    """
    if src is None or str(src).strip() == "":
        raise BoundaryError("未指定源文件。")
    if dst is None or str(dst).strip() == "":
        raise BoundaryError("未指定目标文件。")
    if parent_dir is None or str(parent_dir).strip() == "":
        raise BoundaryError("未指定目标父目录。")

    raw_src = _assert_no_link_components(src, stop_at=None, what="源文件")
    if _is_link_or_junction(raw_src):
        raise BoundaryError(f"安全拦截：源文件 {raw_src.name} 本身是符号链接或目录联接，已拒绝。")
    try:
        src_st = os.lstat(str(raw_src))
    except FileNotFoundError:
        raise BoundaryError(f"找不到源文件：{raw_src.name}。") from None
    except OSError as exc:
        raise BoundaryError(f"源文件无法读取：{raw_src.name}（{type(exc).__name__}）。") from None
    if stat.S_ISLNK(src_st.st_mode):
        raise BoundaryError(f"安全拦截：源文件 {raw_src.name} 是符号链接，已拒绝。")
    if not stat.S_ISREG(src_st.st_mode):
        raise BoundaryError(f"源文件不是普通文件：{raw_src.name}。")

    resolved_src = real_path(raw_src)
    if _ncase(resolved_src) != _ncase(raw_src):
        raise BoundaryError(f"安全拦截：源文件 {raw_src.name} 解析后被重定向。")
    if not is_within(resolved_src, PROJECT_ROOT):
        raise BoundaryError(f"源文件越界：{raw_src.name} 必须位于本工作区内。")
    if is_within(resolved_src, CACHE_ROOT) and not allow_cache:
        raise BoundaryError(f"源文件 {raw_src.name} 位于测试缓存 .travel-cache/ 内，生产命令不允许。")
    if is_sensitive_path(resolved_src):
        raise BoundaryError(f"安全拦截：禁止从敏感路径复制文件（{raw_src.name}）。")

    dst_path = Path(str(dst))
    safe_dst = assert_exact_file_target(
        dst_path,
        parent_dir,
        dst_path.name,
        allow_cache=allow_cache,
    )
    if is_sensitive_path(safe_dst):
        raise BoundaryError(f"安全拦截：禁止向敏感路径复制文件（{safe_dst.name}）。")

    if _ncase(resolved_src) == _ncase(safe_dst):
        return safe_dst

    data = resolved_src.read_bytes()
    atomic_write_bytes(safe_dst, data, mkdir=True)
    return safe_dst


# ---------------------------------------------------------------------------
# Public URL sanitizer (P0-06 / P0-E single source of truth)
# ---------------------------------------------------------------------------

PUBLIC_NAV_QUERY_ALLOWLIST: frozenset[str] = frozenset({
    "api",
    "origin",
    "destination",
    "travelmode",
    "waypoints",
    "dir_action",
    "query",
    "query_place_id",
    "q",
    "ll",
    "from",
    "to",
    "mode",
    "position",
    "keyword",
    "coordinate",
    "callnative",
    "src",
    "name",
    "t",
    "daddr",
    "saddr",
    "dirflg",
    "address",
    "policy",
    "location",
    "region",
    "output",
    "coord_type",
    "title",
    "content",
    "mlat",
    "mlon",
    "zoom",
})

_NAV_HOSTS: frozenset[str] = frozenset({
    "maps.google.com",
    "maps.apple.com",
    "maps.app.goo.gl",
    "uri.amap.com",
    "ditu.amap.com",
    "www.amap.com",
    "amap.com",
    "surl.amap.com",
    "map.baidu.com",
    "api.map.baidu.com",
    "www.openstreetmap.org",
    "openstreetmap.org",
})

TRUSTED_PUBLIC_HOMEPAGES: dict[str, str] = {
    # Airlines (aligned with flight_utils.AIRLINE_STATUS_HOME)
    "ceair.com": "https://www.ceair.com/",
    "airchina.com.cn": "https://www.airchina.com.cn/",
    "csair.com": "https://www.csair.com/",
    "hainanairlines.com": "https://www.hainanairlines.com/",
    "juneyaoair.com": "https://www.juneyaoair.com/",
    "ch.com": "https://www.ch.com/",
    "shenzhenair.com": "https://www.shenzhenair.com/",
    "xiamenair.com": "https://www.xiamenair.com/",
    "sichuanair.com": "https://www.sichuanair.com/",
    "sda.cn": "https://www.sda.cn/",
    "flycua.com": "https://www.flycua.com/",
    "jal.co.jp": "https://www.jal.co.jp/",
    "ana.co.jp": "https://www.ana.co.jp/",
    "flypeach.com": "https://www.flypeach.com/",
    "jetstar.com": "https://www.jetstar.com/",
    "springjapan.com": "https://www.springjapan.com/",
    "skymark.co.jp": "https://www.skymark.co.jp/",
    "koreanair.com": "https://www.koreanair.com/",
    "flyasiana.com": "https://flyasiana.com/",
    "jejuair.net": "https://www.jejuair.net/",
    "twayair.com": "https://www.twayair.com/",
    "jinair.com": "https://www.jinair.com/",
    "cathaypacific.com": "https://www.cathaypacific.com/",
    "hkexpress.com": "https://www.hkexpress.com/",
    "hongkongairlines.com": "https://www.hongkongairlines.com/",
    "airmacau.com.mo": "https://www.airmacau.com.mo/",
    "evaair.com": "https://www.evaair.com/",
    "china-airlines.com": "https://www.china-airlines.com/",
    "tigerairtw.com": "https://www.tigerairtw.com/",
    "starlux-airlines.com": "https://www.starlux-airlines.com/",
    "singaporeair.com": "https://www.singaporeair.com/",
    "flyscoot.com": "https://www.flyscoot.com/",
    "thaiairways.com": "https://www.thaiairways.com/",
    "airasia.com": "https://www.airasia.com/",
    "vietjetair.com": "https://www.vietjetair.com/",
    "vietnamairlines.com": "https://www.vietnamairlines.com/",
    "philippineairlines.com": "https://www.philippineairlines.com/",
    "cebupacificair.com": "https://www.cebupacificair.com/",
    # Major OTAs / lodging / rail / flight status homepages
    "booking.com": "https://www.booking.com/",
    "agoda.com": "https://www.agoda.com/",
    "trip.com": "https://www.trip.com/",
    "ctrip.com": "https://www.ctrip.com/",
    "expedia.com": "https://www.expedia.com/",
    "hotels.com": "https://www.hotels.com/",
    "airbnb.com": "https://www.airbnb.com/",
    "hostelworld.com": "https://www.hostelworld.com/",
    "klook.com": "https://www.klook.com/",
    "kkday.com": "https://www.kkday.com/",
    "rakuten.co.jp": "https://travel.rakuten.co.jp/",
    "jalan.net": "https://www.jalan.net/",
    "jreast.co.jp": "https://www.jreast.co.jp/",
    "jr-central.co.jp": "https://jr-central.co.jp/",
    "westjr.co.jp": "https://www.westjr.co.jp/",
    "tokyometro.jp": "https://www.tokyometro.jp/",
    "keisei.co.jp": "https://www.keisei.co.jp/",
    "12306.cn": "https://www.12306.cn/",
    "umetrip.com": "https://www.umetrip.com/",
    "variflight.com": "https://www.variflight.com/",
    "flightaware.com": "https://www.flightaware.com/",
}

_ALWAYS_PRIVATE_PATH_STEMS: frozenset[str] = frozenset({
    "manage",
    "manage-booking",
    "managebooking",
    "mybooking",
    "my-booking",
    "mybookings",
    "my-bookings",
    "myreservation",
    "my-reservation",
    "myreservations",
    "my-reservations",
    "myorder",
    "my-order",
    "myorders",
    "my-orders",
    "order-detail",
    "orderdetail",
    "booking-detail",
    "bookingdetail",
    "trip-detail",
    "pnr",
    "locator",
    "eticket",
    "e-ticket",
    "boardingpass",
    "boarding-pass",
    "receipt",
    "receipts",
    "invoice",
    "invoices",
    "account",
    "checkout",
    "voucher",
    "vouchers",
    "itinerary",
    "itineraries",
    "confirmation",
    "confirmations",
    "reservation",
    "reservations",
    "order",
    "orders",
    "booking",
    "bookings",
    "member",
    "profile",
    "webcheckin",
    "check-in",
})

_CODE_BEARING_PATH_STEMS: frozenset[str] = frozenset({
    "ticket",
    "tickets",
    "confirm",
    "checkin",
    "payment",
    "payments",
    "res",
    "book",
    "pass",
    "session",
    "token",
    "auth",
})

_PATH_EXT_RE = re.compile(
    r"\.(?:html?|php|aspx?|jsp|do|pdf|png|jpe?g|webp|gif|txt|json|xml|csv|ics|eml|pkpass|docx?|xlsx?)$",
    re.I,
)
_INLINE_SECRET_SEG_RE = re.compile(
    r"(?i)(?:^|[-_/])(?:pnr|conf|ord|order|bk|booking|res|reservation|voucher|itinerary|ticket|etkt|token|auth|locator)[=_-][A-Za-z0-9]{4,}"
)
_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.I)
_MIXED_CODE_RE = re.compile(r"^(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9_-]{5,}$")
_LONG_DIGITS_RE = re.compile(r"^\d{5,}$")
_UPPER_CODE_RE = re.compile(r"^[A-Z][A-Z0-9_-]{5,}$")
_LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1", "0.0.0.0"})
_PUBLIC_TEXT_URL_START_RE = re.compile(r"https?://", re.I)
_TRAILING_URL_PUNCT = ".,;:!?"
# Exact HEAD stop set: only ASCII angle/double-quote/backtick and CJK closing/sentence punctuation.
# Never unconditionally stop on U+2019 `’` (King’s_Cross), fullwidth colon `：` (１２：３０),
# ideographic comma `、` (东京、横浜), fullwidth digits `２`, or halfwidth katakana `ﾄｳｷｮｳ`.
_URL_STOP_CHARS = frozenset('<>"`）】，；。！？')
_WRAPPED_APOS_NEXT_CHARS = frozenset("_-~%")
_UNWRAPPED_APOS_NEXT_CHARS = frozenset("_-~/%&?=#+.")
_ITEM_SEP_BEFORE_QUOTE = frozenset(",;/+&|-")
# ASCII characters that keep a query/fragment going after an unmatched ``)`` (HEAD c3c42d9 kept such
# parentheses inside the URL token, so ``?next=abc)def&token=X`` was scrubbed as one query).
_QUERY_CONT_CHARS = frozenset("-._~%!$&*+,;=:@/?#")


def _is_cjk_prose_char(ch: str) -> bool:
    cp = ord(ch)
    return (
        0x3040 <= cp <= 0x30FF
        or 0x3400 <= cp <= 0x4DBF
        or 0x4E00 <= cp <= 0x9FFF
        or 0xAC00 <= cp <= 0xD7AF
        or 0xF900 <= cp <= 0xFAFF
    )


def _is_internal_apos_next(ch: str, *, wrapped: bool) -> bool:
    if ch.isalnum() and not _is_cjk_prose_char(ch):
        return True
    allowed = _WRAPPED_APOS_NEXT_CHARS if wrapped else _UNWRAPPED_APOS_NEXT_CHARS
    return ch in allowed


def _has_query_continuation(text: str, pos: int) -> bool:
    """Return True if the contiguous non-stop token starting at ``pos`` contains query syntax (``&`` or ``=``).

    Allows balanced ``(...)`` / ``[...]`` inside a continuing value (e.g. ``?q=[JR]東京(南口)&token=X``),
    while stopping on whitespace, URL stop chars, unmatched closers, or another link (``://``).
    """
    n = len(text)
    j = pos
    pa = 0
    sq = 0
    while j < n:
        cj = text[j]
        if cj.isspace() or cj in _URL_STOP_CHARS or cj in "{}":
            return False
        if text.startswith("://", j):
            return False
        if cj == "(":
            pa += 1
        elif cj == ")":
            if pa == 0:
                return False
            pa -= 1
        elif cj == "[":
            sq += 1
        elif cj == "]":
            if sq == 0:
                return False
            sq -= 1
        elif cj in "&=" and pa == 0 and sq == 0:
            return True
        j += 1
    return False


def _scan_url_end(text: str, start: int, *, scan_from: int | None = None) -> int:
    """Scan the exact end index of a URL token starting at ``start``.

    Preserves HEAD's public-text URL boundary semantics while adding balanced
    brackets/parens (``[2001:db8::1]``, ``?order[id]=1``, ``?items[]=a``, ``(wiki)``)
    and distinguishing wrapping quotes (``'url'/'label'``, ``'url'+'label'``,
    ``'url','label'``, ``'url'后...``, ``‘url’后...``) from internal apostrophes
    (``St_John's?q=东京&ref=1``, ``King’s_Cross?ref=1``, ``L’Île-Rousse?ref=1``).
    """
    n = len(text)
    wrapped_sq = start > 0 and text[start - 1] == "'"
    wrapped_curly_sq = start > 0 and text[start - 1] == "‘"
    wrapped_paren = start > 0 and text[start - 1] == "("
    in_unwrapped_sq = False
    i = start if scan_from is None else scan_from
    sq_br = 0
    paren = 0
    for k in range(start, i):
        ck = text[k]
        if ck == "[":
            sq_br += 1
        elif ck == "]" and sq_br > 0:
            sq_br -= 1
        elif ck == "(":
            paren += 1
        elif ck == ")" and paren > 0:
            paren -= 1
    while i < n:
        ch = text[i]
        if ch.isspace() or ch in _URL_STOP_CHARS:
            break
        if ch == "[":
            sq_br += 1
        elif ch == "]":
            if sq_br == 0:
                break
            sq_br -= 1
            if sq_br == 0 and paren == 0 and i + 1 < n and _is_cjk_prose_char(text[i + 1]) and not _has_query_continuation(text, i + 1):
                # ``?lang=en[map]后从西门进入``: a balanced ``]`` followed by plain CJK prose (no ``&``/``=`` ahead)
                # ends the URL so trailing directions stay intact; ``?q=[JR]東京&token=X`` continues scanning.
                i += 1
                break
        elif ch == "(":
            paren += 1
        elif ch == ")":
            if paren == 0:
                in_query = "?" in text[start:i] or "#" in text[start:i]
                nxt = text[i + 1] if i + 1 < n else ""
                if not in_query or not nxt:
                    break
                if wrapped_paren:
                    # For ``(url?k=1)`` or ``[A](url?k=1),[B](url2)``: only cross ``)`` when query text continues
                    # into a later closing ``)`` before any space, stop char, bracket/paren, or ``://``.
                    is_q_nxt = (nxt.isascii() and (nxt.isalnum() or nxt in "&=%_-~")) or _has_query_continuation(text, i + 1)
                    if not is_q_nxt:
                        break
                    j = i + 1
                    has_later_rp = False
                    while j < n:
                        cj = text[j]
                        if cj.isspace() or cj in _URL_STOP_CHARS or cj in "([{}":
                            break
                        if text.startswith("://", j):
                            break
                        if cj == ")":
                            has_later_rp = True
                            break
                        j += 1
                    if not has_later_rp:
                        break
                else:
                    is_ascii_cont = nxt.isascii() and (nxt.isalnum() or nxt in _QUERY_CONT_CHARS)
                    if not (is_ascii_cont or _has_query_continuation(text, i + 1)):
                        break
                # Unmatched ``)`` inside a continuing query stays part of the URL (no query-tail leak).
            else:
                paren -= 1
        elif (ch == "'" and wrapped_sq) or (ch == "’" and wrapped_curly_sq):
            close_q = ch
            open_q = "'" if close_q == "'" else "‘"
            if i + 1 >= n or not _is_internal_apos_next(text[i + 1], wrapped=True):
                break
            has_later_q = False
            j = i + 1
            j_sq, j_pa = sq_br, paren
            while j < n:
                cj = text[j]
                if cj.isspace() or cj in _URL_STOP_CHARS or cj in "{}":
                    break
                if cj == close_q:
                    has_later_q = True
                    break
                if (
                    cj in _ITEM_SEP_BEFORE_QUOTE
                    and j + 1 < n
                    and text[j + 1] == open_q
                    and (open_q != close_q or j == i + 1)
                ):
                    break
                if cj == "[":
                    j_sq += 1
                elif cj == "]":
                    if j_sq == 0:
                        break
                    j_sq -= 1
                elif cj == "(":
                    j_pa += 1
                elif cj == ")":
                    if j_pa == 0:
                        break
                    j_pa -= 1
                j += 1
            if not has_later_q:
                break
        elif ch == "'":
            if in_unwrapped_sq:
                in_unwrapped_sq = False
                i += 1
                continue
            if i + 1 >= n:
                break
            nx = text[i + 1]
            if not _is_internal_apos_next(nx, wrapped=False):
                break
            if nx in _ITEM_SEP_BEFORE_QUOTE and i + 2 < n and text[i + 2] == "'":
                break
            # ``?b=x'Gate-B' entrance``: an apostrophe NOT immediately following a query/URL delimiter
            # that opens a short quoted label closing the token is prose, whereas ``?token='SECRET'`` stays in the URL.
            if i > start and text[i - 1] in "=?&,:/#(":
                in_unwrapped_sq = True
            else:
                k = i + 1
                while k < n and text[k] != "'" and not (text[k].isspace() or text[k] in _URL_STOP_CHARS):
                    k += 1
                if k < n and text[k] == "'" and k > i + 1:
                    after = text[k + 1] if k + 1 < n else ""
                    label = text[i + 1:k]
                    closes_token = (
                        not after
                        or after.isspace()
                        or after in _URL_STOP_CHARS
                        or after in _TRAILING_URL_PUNCT
                        or _is_cjk_prose_char(after)
                    )
                    if closes_token and not any(c in label for c in "?&=/#"):
                        break
        i += 1
    while i > start:
        last = text[i - 1]
        if last in _TRAILING_URL_PUNCT:
            i -= 1
        elif last == ")" and text[start:i].count(")") > text[start:i].count("("):
            i -= 1
        else:
            break
    return i


def _is_nav_url(host: str, path: str) -> bool:
    if host in _NAV_HOSTS:
        return True
    if host in {"google.com", "www.google.com"} and path.startswith("/maps"):
        return True
    return False


def _trusted_homepage_for(host: str) -> str:
    if host in TRUSTED_PUBLIC_HOMEPAGES:
        return TRUSTED_PUBLIC_HOMEPAGES[host]
    for domain, home in TRUSTED_PUBLIC_HOMEPAGES.items():
        if host.endswith("." + domain):
            return home
    return ""


def _looks_like_order_code(segment: str) -> bool:
    stem = _PATH_EXT_RE.sub("", segment).strip()
    if not stem:
        return False
    if _UUID_RE.fullmatch(stem) or _LONG_DIGITS_RE.fullmatch(stem) or _MIXED_CODE_RE.fullmatch(stem):
        return True
    # Pure uppercase reservation code like ABCDEF (must have no lowercase letters)
    if _UPPER_CODE_RE.fullmatch(stem) and not stem.islower():
        return True
    return False


def _has_private_booking_path(raw_path: str) -> bool:
    decoded = raw_path or ""
    for _ in range(3):
        nxt = unquote(decoded)
        if nxt == decoded:
            break
        decoded = nxt
    segments = [seg for seg in decoded.replace("\\", "/").split("/") if seg]
    saw_code_prefix = False
    for seg in segments:
        if _INLINE_SECRET_SEG_RE.search(seg):
            return True
        stem = _PATH_EXT_RE.sub("", seg).lower()
        if stem in _ALWAYS_PRIVATE_PATH_STEMS:
            return True
        if saw_code_prefix and _looks_like_order_code(seg):
            return True
        if stem in _CODE_BEARING_PATH_STEMS:
            saw_code_prefix = True
    return False


def sanitize_public_url(url: Any, *, allow_nav_query: bool = False) -> str:
    """Sanitize a URL for public outputs (HTML, ``app-data``, ``trip-data``, city cards).

    * Accepts only ``http`` / ``https`` URLs with a non-local hostname and no control/space chars.
    * Always strips userinfo (``user:pass@``) and ``#fragment``.
    * Always strips query strings by default (``allow_nav_query=False``).
    * When ``allow_nav_query=True`` AND the URL is on a recognized map/navigation host, keeps
      ONLY whitelisted map-navigation parameters (:data:`PUBLIC_NAV_QUERY_ALLOWLIST`), dropping
      arbitrary ``token=`` / ``pnr=`` / ``key=`` / ``secret=`` parameters.
    * If the path looks like a booking/manage/account/order-code URL, reduces it to the
      curated trusted public homepage (:data:`TRUSTED_PUBLIC_HOMEPAGES`) or drops it (``""``).
    """
    raw = str(url or "").strip()
    if not raw or any(ord(c) < 32 or c.isspace() for c in raw):
        return ""
    try:
        parsed = urlsplit(raw)
        port = parsed.port
    except ValueError:
        return ""
    scheme = parsed.scheme.lower()
    if scheme not in {"http", "https"}:
        return ""
    host = (parsed.hostname or "").strip().lower()
    if not host or host in _LOCAL_HOSTS or host.endswith(".local"):
        return ""

    if _has_private_booking_path(parsed.path):
        return _trusted_homepage_for(host)

    host_part = f"[{host}]" if ":" in host else host
    default_port = 80 if scheme == "http" else 443
    netloc = f"{host_part}:{port}" if (port is not None and port != default_port) else host_part

    clean_query = ""
    if allow_nav_query and parsed.query and _is_nav_url(host, parsed.path):
        kept = [
            (k, v)
            for k, v in parse_qsl(parsed.query, keep_blank_values=False)
            if k.lower() in PUBLIC_NAV_QUERY_ALLOWLIST
        ]
        if kept:
            clean_query = urlencode(kept)

    return urlunsplit((scheme, netloc, parsed.path, clean_query, ""))


def sanitize_public_text_urls(text: str, *, allow_nav_query: bool = False) -> str:
    """Scan ``https?://...`` substrings inside plain text and sanitize or remove them (P0-E).

    * Safe public URLs are replaced in-place with :func:`sanitize_public_url`.
    * Any rejected private / local / order-path URL (where ``sanitize_public_url`` returns
      ``""``) is completely REMOVED/OMITTED so no public renderer (HTML, V1 PDF, Markdown,
      city cards) ever echoes a rejected private URL back as plain text.
    * Plain text without ``http://`` / ``https://`` is returned untouched.
    """
    if text is None:
        return ""
    raw = str(text)
    if not raw:
        return ""
    low = raw.lower()
    if "http://" not in low and "https://" not in low:
        return raw

    dropped_any = False
    parts: list[str] = []
    pos = 0
    for match in _PUBLIC_TEXT_URL_START_RE.finditer(raw):
        if match.start() < pos:
            continue
        end = _scan_url_end(raw, match.start(), scan_from=match.end())
        if end <= match.end():
            continue
        token = raw[match.start():end]
        cleaned = sanitize_public_url(token, allow_nav_query=allow_nav_query)
        if not cleaned:
            dropped_any = True
        parts.append(raw[pos:match.start()])
        parts.append(cleaned)
        pos = end
    out = raw if pos == 0 else ("".join(parts) + raw[pos:])
    if dropped_any:
        out = re.sub(r"(?<=\S)[ \t]{2,}", " ", out)
        out = re.sub(r"[ \t]+\n", "\n", out)
        out = re.sub(r"[ \t]+$", "", out)
        if not out.strip():
            return ""
        if "\n" not in out:
            out = out.strip()
    return out


def _load_privacy_rules() -> dict[str, Any]:
    rules_path = Path(__file__).resolve().parent.parent / "assets" / "privacy_rules.json"
    if rules_path.is_file():
        import json as _json

        data = _json.loads(rules_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return data
    raise RuntimeError(f"Missing canonical privacy rules asset: {rules_path}")


_PRIVACY_RULES = _load_privacy_rules()
_LABELED_SECRET_CN_LABELS = "|".join(_PRIVACY_RULES["cn_secret_labels"])
_LABELED_SECRET_EN_STRICT_LABELS = "|".join(_PRIVACY_RULES["en_strict_secret_labels"])
_LABELED_SECRET_EN_BROAD_LABELS = "|".join(_PRIVACY_RULES["en_broad_secret_labels"])

_LABELED_SECRET_RE = re.compile(
    r"(?:"
    r"(?P<cn_label>" + _LABELED_SECRET_CN_LABELS + r")"
    r"(?:\s*[\(（](?:PNR|Ref\.?|Code|No\.?|ID|编号|号)[\)）])?"
    r"(?P<cn_sep>[ \t]*(?:[:：#=][ \t]*(?:#[ \t]*)?|[ \t]*))"
    r"|"
    r"(?<![A-Za-z0-9_])(?:"
    r"(?P<en_strict>" + _LABELED_SECRET_EN_STRICT_LABELS + r")"
    r"|"
    r"(?P<en_broad>" + _LABELED_SECRET_EN_BROAD_LABELS + r")"
    r")"
    r"\.?"
    r"(?:\s*[\(（](?:PNR|Ref\.?|Code|No\.?|ID|编号|号)[\)）])?"
    r"(?P<en_sep>[ \t]*[:：#=][ \t]*(?:#[ \t]*)?|[ \t]+)"
    r")"
    r"(?P<val>[A-Za-z0-9][A-Za-z0-9_\-/]{2,62}[A-Za-z0-9])"
    r"(?![A-Za-z0-9])",
    re.I,
)

_ETICKET_13_RE = re.compile(r"(?<![+\dA-Za-z])\d{3}[ \t-]?\d{10}(?![\dA-Za-z])")
_DATE_LIKE_VAL_RE = re.compile(
    r"^(?:19|20)\d{2}[-/](?:0?[1-9]|1[0-2])(?:[-/](?:0?[1-9]|[12]\d|3[01]))?$"
)
_YEAR_4_RE = re.compile(r"^(?:19|20)\d{2}$")
_PROSE_STOPWORDS_UPPER: frozenset[str] = frozenset(_PRIVACY_RULES["prose_stopwords_upper"])


def _is_sensitive_labeled_value(match: re.Match[str], full_text: str) -> bool:
    val = match.group("val")
    if _DATE_LIKE_VAL_RE.fullmatch(val):
        return False

    after = full_text[match.end() : match.end() + 3]
    if after.startswith(":") and len(after) >= 2 and after[1].isdigit():
        return False
    if val.isdigit() and len(val) <= 4 and after[:1] in {"年", "月", "日", "元", "円", "块", "%"}:
        return False

    en_broad = match.group("en_broad")
    sep = match.group("cn_sep") if match.group("cn_label") else (match.group("en_sep") or "")
    has_explicit_sep = any(ch in sep for ch in (":", "：", "#", "="))
    digit_count = sum(ch.isdigit() for ch in val)
    has_digit = digit_count > 0
    alpha_only = re.sub(r"[_\-/]", "", val)

    if en_broad:
        low_label = en_broad.lower().replace("-", "")
        if _YEAR_4_RE.fullmatch(val):
            return False
        if low_label == "eticket":
            return digit_count >= 6
        if has_digit:
            return len(val) >= (4 if has_explicit_sep else 5)
        if alpha_only.isalpha() and alpha_only.isupper() and 5 <= len(alpha_only) <= 12 and alpha_only not in _PROSE_STOPWORDS_UPPER:
            return has_explicit_sep or len(alpha_only) == 6
        return False

    # Strict Chinese or English code labels (订单编号, PNR, Booking ref, Order ID, etc.)
    if has_digit:
        if _YEAR_4_RE.fullmatch(val) and not has_explicit_sep:
            return False
        return len(val) >= 4
    if alpha_only.isalpha():
        if alpha_only.upper() in _PROSE_STOPWORDS_UPPER:
            return False
        if alpha_only.isupper() and len(alpha_only) >= 5:
            return True
        if has_explicit_sep and len(alpha_only) >= 5:
            return True
    return False


def sanitize_public_text(text: str, *, allow_nav_query: bool = False) -> str:
    """Sanitize public prose by scrubbing private URLs AND labeled sensitive tokens (P0-E).

    1. Runs :func:`sanitize_public_text_urls` (stripping query tokens / dropping private order URLs).
    2. Removes labeled sensitive tokens (Chinese/English order IDs, booking/reservation/confirmation
       codes, PNRs, e-ticket numbers, passport/ID numbers) and standalone 13-digit IATA e-ticket
       numbers, without mangling normal prices (``¥1,200``), times (``09:30``), dates
       (``2027-04-10``), or public emergency phone numbers (``110``, ``119``).
    """
    if text is None:
        return ""
    out = sanitize_public_text_urls(text, allow_nav_query=allow_nav_query)
    if not out:
        return ""

    redacted = False

    def _repl_labeled(match: re.Match[str]) -> str:
        nonlocal redacted
        if not _is_sensitive_labeled_value(match, out):
            return match.group(0)
        redacted = True
        return ""

    out = _LABELED_SECRET_RE.sub(_repl_labeled, out)

    def _repl_eticket(match: re.Match[str]) -> str:
        nonlocal redacted
        redacted = True
        return ""

    out = _ETICKET_13_RE.sub(_repl_eticket, out)

    if not redacted:
        return out

    for _ in range(2):
        out = re.sub(r"\(\s*[:：,，;；·、\-|/]*\s*\)", "", out)
        out = re.sub(r"（\s*[:：,，;；·、\-|/]*\s*）", "", out)
        out = re.sub(r"\[\s*[:：,，;；·、\-|/]*\s*\]", "", out)
        out = re.sub(r"【\s*[:：,，;；·、\-|/]*\s*】", "", out)
    out = re.sub(r"(?<=\S)[ \t]{2,}", " ", out)
    out = re.sub(r"([,，;；·、|])(?:[ \t]*[,，;；·、|])+", r"\1", out)
    out = re.sub(r"[ \t]+([,，;；。！？])", r"\1", out)
    out = re.sub(r"[ \t]+\n", "\n", out)
    out = re.sub(r"[ \t]+$", "", out)
    if not out.strip():
        return ""
    if "\n" not in out:
        out = out.strip()
        out = re.sub(r"^[,，;；·、|]+", "", out).strip()
        out = re.sub(r"[,，;；·、|]+$", "", out).strip()
    return out
