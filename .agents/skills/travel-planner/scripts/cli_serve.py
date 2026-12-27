"""Strictly read-only single-file HTTP server for transferring finalized HTML (extracted from travel_cli.py)."""
from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import socket
import sys
import threading
from typing import Any, Callable
from urllib.parse import quote, unquote

from boundary import (
    assert_no_link_ancestors,
    assert_trip_dir_output,
    assert_trip_file,
    real_path,
)
from cli_cache import _is_symlink_or_junction


def detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def detect_lan_ipv6() -> str:
    try:
        with socket.socket(socket.AF_INET6, socket.SOCK_DGRAM) as s:
            s.connect(("2001:4860:4860::8888", 80))
            cand = str(s.getsockname()[0]).split("%", 1)[0]
            ip = ipaddress.IPv6Address(cand)
            if not ip.is_loopback and not ip.is_link_local and not ip.is_unspecified:
                return cand
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET6):
            cand = str(info[4][0]).split("%", 1)[0]
            ip = ipaddress.IPv6Address(cand)
            if not ip.is_loopback and not ip.is_link_local and not ip.is_unspecified:
                return cand
    except Exception:
        pass
    return ""


def _rel_to_trip(path: Path, trip_dir: Path) -> str:
    return os.path.relpath(real_path(path), real_path(trip_dir)).replace("\\", "/")


def run_serve(
    args: argparse.Namespace,
    *,
    detect_lan_ip_fn: Callable[[], str] = detect_lan_ip,
    detect_lan_ipv6_fn: Callable[[], str] = detect_lan_ipv6,
    http_server_cls: type | None = None,
) -> int:
    """Strictly read-only single-file HTTP server for opening/saving ONLY the manifest-verified finalized HTML."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from gate import (
        build_manifest_path,
        check_source_against_manifest,
        describe_source_errors,
        verify_build_manifest_match,
    )

    base_http_cls = http_server_cls or ThreadingHTTPServer
    resolved = assert_trip_file(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    manifest_path = build_manifest_path(trip_dir, "full")
    assert_no_link_ancestors(manifest_path, stop_at=trip_dir)
    if not manifest_path.is_file() or _is_symlink_or_junction(manifest_path):
        print("拦截：找不到定稿构建清单（.review/build-manifest-full.json），请先执行 final 定稿。", file=sys.stderr)
        return 5

    try:
        mdata = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except Exception:
        print("拦截：构建清单 JSON 损坏，请重新执行 final 定稿。", file=sys.stderr)
        return 5
    h_entry = (mdata.get("files") or {}).get("handbook_html") if isinstance(mdata, dict) else None
    manifest_rel = str(h_entry.get("path") or "").strip().replace("\\", "/") if isinstance(h_entry, dict) else ""
    if not manifest_rel or not manifest_rel.lower().endswith(".html"):
        print("拦截：构建清单缺少合法的 handbook_html（.html）记录，请重新执行 final 定稿。", file=sys.stderr)
        return 5
    manifest_html_path = assert_trip_dir_output(trip_dir / manifest_rel, trip_dir, allow_cache=args.allow_cache)
    if manifest_html_path.name not in ("行程总规划.html", "handbook.html"):
        print(f"拦截：构建清单 handbook_html 文件名不被允许（{manifest_html_path.name}）。", file=sys.stderr)
        return 5

    if args.html is not None:
        explicit_path = assert_trip_dir_output(args.html, trip_dir, allow_cache=args.allow_cache)
        if explicit_path.suffix.lower() != ".html" or os.path.normcase(str(real_path(explicit_path))) != os.path.normcase(str(real_path(manifest_html_path))):
            print("拦截：serve 仅允许托管当前构建清单登记的定稿 HTML（拒绝任意 --html 文件路径）。", file=sys.stderr)
            return 2
        handbook_path = explicit_path
    else:
        handbook_path = manifest_html_path

    if not handbook_path.is_file() or _is_symlink_or_junction(handbook_path):
        print(f"错误：找不到有效定稿手册 {handbook_path.name}，请先执行 final 定稿。", file=sys.stderr)
        return 1

    m_ok, m_reason, m_det = verify_build_manifest_match(manifest_path, handbook_path, source_path=resolved)
    if not m_ok and isinstance(mdata, dict):
        from gate import V3_DIGEST_VERSION
        from schema_model import normalize_trip

        if mdata.get("digest_version") == V3_DIGEST_VERSION:
            try:
                v3_raw = json.loads(resolved.read_text(encoding="utf-8-sig"))
                v3_trip = normalize_trip(v3_raw) if isinstance(v3_raw, dict) else {}
                v3_ok, v3_reason, v3_det = verify_build_manifest_match(
                    manifest_path,
                    handbook_path,
                    trip=v3_trip,
                    source_path=resolved,
                    expected_digest_version=V3_DIGEST_VERSION,
                )
                if v3_ok:
                    m_ok, m_reason, m_det = v3_ok, v3_reason, v3_det
            except (OSError, ValueError):
                pass
    if not m_ok:
        print(f"拦截：{m_reason}", file=sys.stderr)
        return 5
    src_errs = check_source_against_manifest(resolved, manifest_path)
    if src_errs:
        print(f"拦截：{describe_source_errors(src_errs)}", file=sys.stderr)
        return 5

    payload = handbook_path.read_bytes()
    expected_sha = str((m_det or {}).get("expected_sha256") or "")
    if not expected_sha or hashlib.sha256(payload).hexdigest() != expected_sha:
        print("拦截：定稿手册读取期间哈希不一致，已中止托管。", file=sys.stderr)
        return 5
    allowed_paths = {"/", f"/{handbook_path.name}", "/handbook.html"}
    stop_event = threading.Event()
    once = bool(getattr(args, "once", False))
    download_mode = bool(getattr(args, "download", False))
    once_lock = threading.Lock()
    once_state = {"claimed": False, "completed": False}
    ascii_dl_name = "handbook.html"
    utf8_dl_name = quote(handbook_path.name, safe="")

    class _SingleFileHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *msg_args: Any) -> None:  # noqa: A002
            return

        def _handle(self, send_body: bool) -> None:
            raw_path = unquote(self.path.split("?", 1)[0])
            if raw_path not in allowed_paths:
                self.send_error(404, "Not Found")
                return
            claimed_this_get = False
            if once:
                with once_lock:
                    if not send_body:
                        if once_state["completed"]:
                            self.send_error(410, "Gone")
                            return
                    else:
                        if once_state["claimed"] or once_state["completed"]:
                            self.send_error(410, "Gone (single-use transfer already claimed)")
                            return
                        once_state["claimed"] = True
                        claimed_this_get = True
            try:
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                if download_mode:
                    self.send_header(
                        "Content-Disposition",
                        f"attachment; filename=\"{ascii_dl_name}\"; filename*=UTF-8''{utf8_dl_name}",
                    )
                self.end_headers()
                if send_body:
                    self.wfile.write(payload)
            except (BrokenPipeError, ConnectionResetError, OSError):
                if claimed_this_get:
                    with once_lock:
                        if not once_state["completed"]:
                            once_state["claimed"] = False
                return
            if claimed_this_get:
                with once_lock:
                    once_state["completed"] = True
                stop_event.set()

        def do_GET(self) -> None:
            self._handle(True)

        def do_HEAD(self) -> None:
            self._handle(False)

    raw_host = str(args.host or "127.0.0.1").strip()
    clean_host = raw_host[1:-1] if (raw_host.startswith("[") and raw_host.endswith("]")) else raw_host
    port = int(args.port or 0)
    bind_host = clean_host
    addr_family = socket.AF_INET
    is_loopback = False
    is_wildcard = False

    if clean_host.lower() == "localhost":
        is_loopback = True
        addr_family = socket.AF_INET
    else:
        try:
            ip_obj = ipaddress.ip_address(clean_host.split("%", 1)[0])
        except ValueError:
            try:
                infos = socket.getaddrinfo(clean_host, port or 0, type=socket.SOCK_STREAM)
            except OSError as exc:
                print(f"错误：无法解析或绑定监听地址 --host {raw_host!r}：{exc}", file=sys.stderr)
                return 2
            if not infos:
                print(f"错误：无法解析监听地址 --host {raw_host!r}。", file=sys.stderr)
                return 2
            addr_family = infos[0][0]
            try:
                is_loopback = all(
                    ipaddress.ip_address(str(info[4][0]).split("%", 1)[0]).is_loopback
                    for info in infos
                )
            except ValueError:
                is_loopback = False
        else:
            addr_family = socket.AF_INET6 if isinstance(ip_obj, ipaddress.IPv6Address) else socket.AF_INET
            is_loopback = bool(ip_obj.is_loopback)
            is_wildcard = bool(ip_obj.is_unspecified)

    class _IPv6ThreadingHTTPServer(base_http_cls):  # type: ignore[valid-type,misc]
        address_family = socket.AF_INET6

    server_cls = _IPv6ThreadingHTTPServer if addr_family == socket.AF_INET6 else base_http_cls
    try:
        server = server_cls((bind_host, port), _SingleFileHandler)
    except OSError as exc:
        print(f"错误：无法绑定监听地址 {raw_host}:{port}：{exc}", file=sys.stderr)
        return 2

    actual_port = server.server_address[1]
    is_lan = not is_loopback
    url_placeholder = False
    if is_wildcard:
        if addr_family == socket.AF_INET:
            display_host = detect_lan_ip_fn()
        else:
            detected_v6 = detect_lan_ipv6_fn()
            if detected_v6:
                display_host = detected_v6
            else:
                display_host = "<your-ipv6-address>"
                url_placeholder = True
    else:
        display_host = clean_host
    url_host = f"[{display_host}]" if (":" in display_host or url_placeholder) else display_host
    url = f"http://{url_host}:{actual_port}/"
    if url_placeholder:
        hint = (
            "LAN mode active (IPv6 wildcard bind): no globally/LAN-routable IPv6 interface address was auto-detected. "
            "Replace <your-ipv6-address> with this computer's LAN IPv6 address (or re-run with --host 0.0.0.0 --once on IPv4 Wi-Fi). "
            "Use ONLY on trusted private Wi-Fi. Press Ctrl+C to stop."
        )
    elif is_lan:
        hint = (
            "LAN mode active: externally reachable bind — use ONLY on trusted private Wi-Fi (prefer --once so server exits immediately after transfer). "
            "iPhone Safari offline: tap Share -> Options -> Web Archive -> Save to Files (do NOT rely on Add to Home Screen on LAN HTTP — it creates an online bookmark, not an offline copy). "
            "Android Chrome/Firefox: pass --download (or tap Download) to save locally and open offline. Press Ctrl+C to stop."
        )
    else:
        hint = (
            "Localhost only: open in browser or pass --host 0.0.0.0 --once --qr on trusted private Wi-Fi to transfer to phone. Press Ctrl+C to stop."
        )
    qr_requested = bool(getattr(args, "qr", False))
    qr_disabled = bool(getattr(args, "no_qr", False))
    should_print_qr = (not url_placeholder) and (not qr_disabled) and (qr_requested or (is_lan and sys.stderr.isatty()))
    qr_printed = False
    if should_print_qr:
        try:
            from qr_ascii import render_terminal_qr

            qr_art = render_terminal_qr(url, ansi=sys.stderr.isatty())
            print(f"\nScan QR to open {url}\n{qr_art}\n", file=sys.stderr, flush=True)
            qr_printed = True
        except Exception:
            qr_printed = False
    info = {
        "stage": "serve",
        "trip": trip_dir.name,
        "handbook_rel": _rel_to_trip(handbook_path, trip_dir),
        "bytes": len(payload),
        "url": url,
        "url_placeholder": url_placeholder,
        "host": clean_host,
        "port": actual_port,
        "lan_mode": is_lan,
        "download_mode": download_mode,
        "qr_printed": qr_printed,
        "read_only": True,
        "hint": hint,
    }
    print(json.dumps(info, ensure_ascii=False, indent=2), flush=True)

    timeout_s = float(getattr(args, "timeout", 0) or 0)
    if timeout_s > 0:
        timer = threading.Timer(timeout_s, server.shutdown)
        timer.daemon = True
        timer.start()
    if once:
        watcher = threading.Thread(target=lambda: (stop_event.wait(), server.shutdown()), daemon=True)
        watcher.start()
    try:
        server.serve_forever(poll_interval=0.1)
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0
