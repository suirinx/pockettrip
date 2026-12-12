"""Shared low-level I/O primitives for the travel-planner scripts (v5.0).

One implementation of the three things every state-writing module needs:

* ``file_write_lock(lock_path)`` -- OS kernel advisory lock (``msvcrt.locking`` on Windows,
  ``fcntl.flock`` on POSIX) on a FIXED lock file that is never unlinked.  A hard-killed
  holder releases automatically (kernel-owned), so there is no "stale lock by file age"
  heuristic anywhere.  Same semantics as ``schema_model.trip_write_lock``.
  Re-entrant within one thread (nested ``with`` on the same path just bumps a depth
  counter) and also honours an explicit ``_already_locked=True`` guard for callers that
  pass lock ownership down a call chain.
* ``atomic_write_bytes / atomic_write_text / atomic_write_json`` -- temp file in the same
  directory, ``fsync``, ``os.replace`` with a short Windows retry loop (AV scanners /
  indexers briefly hold handles), temp cleanup on every failure path.
* ``read_json_strict_or_missing(path, default_factory)`` -- returns the default ONLY when
  the file does not exist.  An existing file that cannot be read, is not valid JSON, or
  has the wrong root type raises ``CorruptStateError`` and is left byte-for-byte intact.
  Never returns an empty default for an existing file.

This module is boundary-agnostic: callers validate paths with ``boundary.py`` first
(``boundary.assert_lock_file`` / ``assert_exact_file_target`` / ``assert_private_dir_safe``).
It only refuses the obviously dangerous case of a lock/target path that is itself a
symlink or junction.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import stat
import tempfile
import threading
import time
from typing import Any, Callable, Iterator

__all__ = [
    "CorruptStateError",
    "LockTimeoutError",
    "file_write_lock",
    "is_lock_held",
    "atomic_write_bytes",
    "atomic_write_text",
    "atomic_write_json",
    "read_json_strict_or_missing",
    "read_text_strict_or_missing",
    "json_dumps_stable",
]

DEFAULT_LOCK_TIMEOUT_S = 10.0
_REPLACE_RETRIES = 12
_REPLACE_BACKOFF_S = 0.05
_RAW_PROJECT_ROOT = Path(os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), *[".."] * 4)))
_REAL_PROJECT_ROOT = Path(os.path.realpath(str(_RAW_PROJECT_ROOT)))


class CorruptStateError(RuntimeError):
    """An existing state file is unreadable / not JSON / wrong root type.

    Deliberately NOT a subclass of ``ValueError`` or ``OSError`` so legacy
    ``except (OSError, ValueError): return {}`` fall-backs cannot swallow it.
    The offending file is never modified or deleted.  ``path`` is kept for callers;
    ``str(exc)`` only contains the file NAME (no absolute local path).
    """

    def __init__(self, message: str, *, path: Path | None = None, reason: str = "") -> None:
        super().__init__(message)
        self.path = path
        self.reason = reason


class LockTimeoutError(TimeoutError):
    """Raised when ``file_write_lock`` cannot acquire the lock within ``timeout_s``."""


# ---------------------------------------------------------------------------
# Links helper (kept local so io_primitives does not import boundary)
# ---------------------------------------------------------------------------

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


def _ncase(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _assert_write_ancestors_safe(
    path: Path,
    *,
    stop_at: str | Path | None = None,
    what: str = "写入目标",
) -> None:
    """Reject ``..`` segments and any symlink/junction on ``path`` or its raw ancestors.

    Walks from ``path`` upward until ``stop_at`` (if provided) or the workspace / tempdir
    root, so pre-resolution directory junctions (e.g. a hijacked ``定稿/插画路线图`` or
    ``.review`` dir) are caught before creating temp files or replacing targets.
    """
    if ".." in path.parts:
        raise PermissionError(f"拒绝{what}：路径中禁止使用 .. 上跳（{path.name}）。")
    raw_abs = Path(os.path.abspath(str(path)))
    if _is_link_or_junction(raw_abs):
        raise PermissionError(f"拒绝{what}符号链接或目录联接目标：{raw_abs.name}")
    if stop_at is not None:
        anchors = {_ncase(stop_at), _ncase(os.path.realpath(str(stop_at)))}
    else:
        tmp_dir = tempfile.gettempdir()
        anchors = {
            _ncase(_RAW_PROJECT_ROOT),
            _ncase(_REAL_PROJECT_ROOT),
            _ncase(tmp_dir),
            _ncase(os.path.realpath(tmp_dir)),
        }
    cur = raw_abs.parent
    while True:
        if _ncase(cur) in anchors:
            return
        if _is_link_or_junction(cur):
            raise PermissionError(f"拒绝{what}：祖先目录 {cur.name or cur} 是符号链接或目录联接。")
        parent = cur.parent
        if parent == cur:
            return
        cur = parent


# ---------------------------------------------------------------------------
# Kernel file lock
# ---------------------------------------------------------------------------

_held_lock = threading.local()


def _held_map() -> dict[str, int]:
    m = getattr(_held_lock, "depths", None)
    if m is None:
        m = {}
        _held_lock.depths = m
    return m


def _lock_key(lock_path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(lock_path)))


def is_lock_held(lock_path: str | Path) -> bool:
    """True when the CURRENT thread already holds ``file_write_lock(lock_path)``."""
    return _held_map().get(_lock_key(Path(lock_path)), 0) > 0


@contextmanager
def file_write_lock(
    lock_path: str | Path,
    *,
    timeout_s: float = DEFAULT_LOCK_TIMEOUT_S,
    _already_locked: bool = False,
) -> Iterator[Path]:
    """Hold an exclusive OS kernel lock on ``lock_path`` for the ``with`` body.

    * The lock file is created if missing (its parent directory must already exist,
      otherwise ``FileNotFoundError``) and is NEVER unlinked afterwards.
    * ``lock_path`` itself must not be a symlink / junction (``PermissionError``).
    * Re-entrant in the same thread: a nested ``file_write_lock`` on the same path yields
      immediately without touching the kernel lock.  ``_already_locked=True`` does the
      same for callers that know an outer frame holds it (mirrors ``ledger._already_locked``).
    * Cross-process / cross-thread contention: polls every 50 ms until ``timeout_s``,
      then raises ``LockTimeoutError`` (a ``TimeoutError``).
    * Yields the lock ``Path``.
    """
    lock_path = Path(lock_path)
    key = _lock_key(lock_path)
    depths = _held_map()
    if _already_locked or depths.get(key, 0) > 0:
        depths[key] = depths.get(key, 0) + 1
        try:
            yield lock_path
        finally:
            depths[key] -= 1
            if depths[key] <= 0:
                depths.pop(key, None)
        return

    _assert_write_ancestors_safe(lock_path, what="锁文件")
    if not lock_path.parent.is_dir():
        raise FileNotFoundError(f"锁文件所在目录不存在：{lock_path.parent.name}")

    is_win = os.name == "nt"
    if is_win:
        import msvcrt  # type: ignore[import-not-found]
    else:
        import fcntl  # type: ignore[import-not-found]

    deadline = time.monotonic() + max(0.0, float(timeout_s))
    fd: int | None = None
    while True:
        cur_fd: int | None = None
        try:
            cur_fd = os.open(str(lock_path), os.O_CREAT | os.O_RDWR)
            if is_win:
                os.lseek(cur_fd, 0, os.SEEK_SET)
                msvcrt.locking(cur_fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(cur_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                try:
                    st_path = os.stat(lock_path)
                    st_fd = os.fstat(cur_fd)
                    if st_path.st_ino != st_fd.st_ino or st_path.st_dev != st_fd.st_dev:
                        os.close(cur_fd)
                        cur_fd = None
                        continue
                except FileNotFoundError:
                    os.close(cur_fd)
                    cur_fd = None
                    continue
            fd = cur_fd
            try:
                payload = f"{os.getpid()}\n".encode("ascii")
                if is_win:
                    # Byte 0 is the locked region; write the pid after it.
                    os.lseek(fd, 1, os.SEEK_SET)
                    os.write(fd, payload)
                    os.ftruncate(fd, 1 + len(payload))
                else:
                    os.lseek(fd, 0, os.SEEK_SET)
                    os.write(fd, payload)
                    os.ftruncate(fd, len(payload))
                os.lseek(fd, 0, os.SEEK_SET)
            except OSError:
                pass
            break
        except (BlockingIOError, PermissionError, OSError):
            if cur_fd is not None:
                try:
                    os.close(cur_fd)
                except OSError:
                    pass
            if time.monotonic() >= deadline:
                raise LockTimeoutError(f"等待写锁超时：{lock_path.name}") from None
            time.sleep(0.05)

    depths[key] = 1
    try:
        yield lock_path
    finally:
        depths.pop(key, None)
        try:
            if is_win:
                os.lseek(fd, 0, os.SEEK_SET)
                msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        try:
            os.close(fd)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Atomic writes
# ---------------------------------------------------------------------------

def _fsync_dir(directory: Path) -> None:
    if os.name == "nt":
        return  # directory handles cannot be fsynced on Windows; NTFS rename is journaled.
    try:
        dfd = os.open(str(directory), os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(dfd)
    except OSError:
        pass
    finally:
        os.close(dfd)


def _replace_with_retry(src: str, dst: Path) -> None:
    last: OSError | None = None
    for attempt in range(_REPLACE_RETRIES):
        try:
            os.replace(src, str(dst))
            return
        except PermissionError as exc:  # Windows: target briefly opened by AV / indexer / reader
            last = exc
            if os.name != "nt":
                raise
            time.sleep(_REPLACE_BACKOFF_S * (attempt + 1))
    assert last is not None
    raise last


def atomic_write_bytes(
    path: str | Path,
    data: bytes,
    *,
    mkdir: bool = True,
    stop_at: str | Path | None = None,
) -> None:
    """Atomically replace ``path`` with ``data`` (temp in same dir + fsync + os.replace).

    Refuses when the target or any raw ancestor up to ``stop_at`` / workspace root is a
    symlink / junction (``PermissionError``) or when the target is a directory
    (``IsADirectoryError``).  On any failure the original file is untouched and the temp
    file is removed.
    """
    if not isinstance(data, (bytes, bytearray, memoryview)):
        raise TypeError("atomic_write_bytes 需要 bytes 数据。")
    path = Path(path)
    _assert_write_ancestors_safe(path, stop_at=stop_at, what="写入目标")
    if path.is_dir():
        raise IsADirectoryError(f"写入目标是目录而非文件：{path.name}")
    if mkdir:
        path.parent.mkdir(parents=True, exist_ok=True)
        _assert_write_ancestors_safe(path, stop_at=stop_at, what="写入目标")
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(bytes(data))
            fh.flush()
            os.fsync(fh.fileno())
        _assert_write_ancestors_safe(path, stop_at=stop_at, what="写入目标")
        _replace_with_retry(tmp_name, path)
        _fsync_dir(path.parent)
    finally:
        if os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def atomic_write_text(
    path: str | Path,
    text: str,
    *,
    encoding: str = "utf-8",
    newline: str | None = "\n",
    mkdir: bool = True,
    stop_at: str | Path | None = None,
) -> None:
    """Atomically write ``text``.

    ``newline="\\n"`` (default) normalises every line ending to LF, matching the legacy
    ``NamedTemporaryFile(newline="\\n")`` writers.  ``newline=None`` writes the string
    verbatim (no translation), ``"\\r\\n"`` converts to CRLF.
    """
    if not isinstance(text, str):
        raise TypeError("atomic_write_text 需要 str 文本。")
    if newline is not None:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        if newline != "\n":
            text = text.replace("\n", newline)
    atomic_write_bytes(path, text.encode(encoding), mkdir=mkdir, stop_at=stop_at)


def json_dumps_stable(
    obj: Any,
    *,
    ensure_ascii: bool = False,
    indent: int | None = 2,
    sort_keys: bool = False,
    trailing_newline: bool = True,
) -> str:
    """The canonical on-disk JSON text used by ``atomic_write_json``."""
    text = json.dumps(obj, ensure_ascii=ensure_ascii, indent=indent, sort_keys=sort_keys)
    return text + "\n" if trailing_newline else text


def atomic_write_json(
    path: str | Path,
    obj: Any,
    *,
    ensure_ascii: bool = False,
    indent: int | None = 2,
    sort_keys: bool = False,
    trailing_newline: bool = True,
    newline: str | None = "\n",
    mkdir: bool = True,
    stop_at: str | Path | None = None,
) -> None:
    """Serialise ``obj`` (``json.dumps`` BEFORE touching disk, so a non-serialisable
    object never truncates anything) and write it atomically."""
    text = json_dumps_stable(
        obj, ensure_ascii=ensure_ascii, indent=indent, sort_keys=sort_keys, trailing_newline=trailing_newline
    )
    atomic_write_text(path, text, newline=newline, mkdir=mkdir, stop_at=stop_at)


# ---------------------------------------------------------------------------
# Strict reads
# ---------------------------------------------------------------------------

def read_text_strict_or_missing(path: str | Path, *, encoding: str = "utf-8-sig") -> str | None:
    """Return file text, ``None`` ONLY if the file does not exist; raise ``CorruptStateError``
    when it exists but is a directory / link-to-nowhere / unreadable / undecodable."""
    path = Path(path)
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        if _is_link_or_junction(path):
            raise CorruptStateError(f"状态文件是失效链接：{path.name}", path=path, reason="dangling_link") from None
        return None
    except IsADirectoryError:
        raise CorruptStateError(f"状态文件位置被目录占用：{path.name}", path=path, reason="is_directory") from None
    except PermissionError as exc:
        if path.is_dir():
            raise CorruptStateError(f"状态文件位置被目录占用：{path.name}", path=path, reason="is_directory") from None
        raise CorruptStateError(f"状态文件无法读取：{path.name}（{type(exc).__name__}）", path=path, reason="unreadable") from None
    except OSError as exc:
        raise CorruptStateError(f"状态文件无法读取：{path.name}（{type(exc).__name__}）", path=path, reason="unreadable") from None
    try:
        return raw.decode(encoding)
    except UnicodeDecodeError:
        raise CorruptStateError(f"状态文件编码损坏（非 UTF-8）：{path.name}", path=path, reason="bad_encoding") from None


def read_json_strict_or_missing(
    path: str | Path,
    default_factory: Callable[[], Any] | None = dict,
    *,
    expect_type: type | tuple[type, ...] | None = dict,
    encoding: str = "utf-8-sig",
) -> Any:
    """Load JSON state.

    * File missing (``FileNotFoundError``) -> ``default_factory()`` (``None`` if no factory).
    * File exists but unreadable / empty / invalid JSON / root not ``expect_type`` ->
      ``CorruptStateError``; the file is never modified.
    * ``expect_type=None`` disables the root-type check.
    """
    path = Path(path)
    text = read_text_strict_or_missing(path, encoding=encoding)
    if text is None:
        return default_factory() if default_factory is not None else None
    if not text.strip():
        raise CorruptStateError(f"状态文件为空（疑似写入中断）：{path.name}", path=path, reason="empty")
    try:
        data = json.loads(text)
    except ValueError as exc:
        line = getattr(exc, "lineno", None)
        where = f"第 {line} 行" if line else ""
        raise CorruptStateError(f"状态文件 JSON 损坏{where}：{path.name}（原文件已保留，请人工修复后重试）", path=path, reason="bad_json") from None
    if expect_type is not None and not isinstance(data, expect_type):
        names = expect_type.__name__ if isinstance(expect_type, type) else "/".join(t.__name__ for t in expect_type)
        raise CorruptStateError(
            f"状态文件根结构错误：{path.name} 期望 {names}，实际 {type(data).__name__}（原文件已保留）",
            path=path,
            reason="wrong_root_type",
        )
    return data
