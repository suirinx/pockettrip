"""Playwright/Node rasterization, environment doctor, and one-step renderer setup."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from typing import Any

from boundary import PROJECT_ROOT, TRIPS_ROOT
from cli_layout import (
    ASSETS_DIR,
    EXPORT_CJS,
    _CARD_SCALE,
    _cli_attr,
    _exclusive_mode,
)


def rasterize(
    jobs: list[tuple[str, Path, int, int, str]],
    scratch: Path,
    *,
    allowed_root: Path | None = None,
    locale: str = "zh-CN",
) -> None:
    node = shutil.which("node")
    if not node:
        raise RuntimeError("找不到 Node.js，无法执行 PDF/PNG 导出。")
    tasks = []
    for i, (markup, target, width, height, kind) in enumerate(jobs):
        target.parent.mkdir(parents=True, exist_ok=True)
        html_file = scratch / f"job-{i:04d}.html"
        html_file.write_text(markup, encoding="utf-8")
        task: dict[str, Any] = {
            "url": html_file.as_uri(),
            "target": str(target),
            "width": width,
            "height": height,
            "kind": kind,
            "locale": locale,
        }
        if kind == "card":
            task["scale"] = _CARD_SCALE
        if allowed_root is not None:
            task["allowedRoot"] = str(allowed_root)
        tasks.append(task)
    manifest = scratch / "jobs.json"
    manifest.write_text(json.dumps(tasks, ensure_ascii=False), encoding="utf-8")
    env = dict(os.environ)
    env.setdefault("POCKETTRIP_HOME", str(_cli_attr("PROJECT_ROOT", PROJECT_ROOT)))
    _cli_attr("subprocess", subprocess).run([node, str(_cli_attr("EXPORT_CJS", EXPORT_CJS)), str(manifest)], check=True, env=env)


def cmd_doctor(args: argparse.Namespace) -> int:
    mods = {m: bool(importlib.util.find_spec(m)) for m in ("PIL", "mapbox_vector_tile", "tzdata", "openpyxl")}
    node = shutil.which("node")
    smoke = bool(getattr(args, "smoke", False))
    eff_project_root = _cli_attr("PROJECT_ROOT", PROJECT_ROOT)
    eff_trips_root = _cli_attr("TRIPS_ROOT", TRIPS_ROOT)
    eff_assets_dir = _cli_attr("ASSETS_DIR", ASSETS_DIR)
    pw_info: dict[str, Any] = {"ok": False, "error": "node missing"}
    if node:
        flag = "--smoke" if smoke else "--check"
        doc_env = dict(os.environ)
        doc_env.setdefault("POCKETTRIP_HOME", str(eff_project_root))
        proc = _cli_attr("subprocess", subprocess).run([node, str(_cli_attr("EXPORT_CJS", EXPORT_CJS)), flag], capture_output=True, text=True, encoding="utf-8", errors="replace", env=doc_env)
        if proc.returncode == 0:
            try:
                pw_info = json.loads(proc.stdout.strip())
            except Exception:
                pw_info = {"ok": True, "raw": proc.stdout.strip()}
        else:
            pw_info = {"ok": False, "error": (proc.stderr or proc.stdout).strip()}
    offline_assets = {
        "figtree_woff2": (eff_assets_dir / "fonts" / "figtree-latin.woff2").is_file(),
        "jetbrains_mono_woff2": (eff_assets_dir / "fonts" / "jetbrains-mono-latin.woff2").is_file(),
        "leaflet_js": (eff_assets_dir / "vendor" / "leaflet" / "leaflet.js").is_file(),
        "leaflet_css": (eff_assets_dir / "vendor" / "leaflet" / "leaflet.css").is_file(),
        "airports_min_json": (eff_assets_dir / "airports.min.json").is_file(),
    }
    planner_ok = all(mods.values()) and all(offline_assets.values())
    renderer_ok = bool(pw_info.get("ok"))
    report = {
        "ok": planner_ok and renderer_ok,
        "planner_ok": planner_ok,
        "renderer_ok": renderer_ok,
        "smoke_tested": smoke,
        "project_root": str(eff_project_root),
        "trips_root": str(eff_trips_root),
        "python": sys.version.split()[0],
        "python_modules": mods,
        "offline_assets": offline_assets,
        "node": node,
        "playwright_browser": pw_info,
    }
    if not renderer_ok:
        report["renderer_setup_hint"] = (
            "Run `uv run --frozen pockettrip setup-renderer --apply` (installs playwright-core into user-level cache), "
            "or run pure-Python `draft --html-only` + `final --confirmed --html-only` without Node/Chromium."
        )
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def _trusted_user_renderer_dir() -> Path:
    if sys.platform == "win32":
        raw_base = (os.environ.get("LOCALAPPDATA") or "").strip()
        base = os.path.abspath(raw_base) if raw_base else str(Path.home() / "AppData" / "Local")
        return Path(base) / "pockettrip" / "renderer"
    xdg = (os.environ.get("XDG_CACHE_HOME") or "").strip()
    base_dir = Path(os.path.abspath(xdg)) if xdg else (Path.home() / ".cache")
    return base_dir / "pockettrip" / "renderer"


def _npm_install_cmd(node_exe: str | None, npm_exe: str | None, target_dir: Path) -> tuple[list[str], str]:
    """Build npm install argv safely; avoid cmd.exe .CMD caret-stripping on Windows when npm-cli.js is adjacent."""
    pkg = "playwright-core@^1.52.0"
    base_args = ["install", "--prefix", str(target_dir), "--no-audit", "--no-fund"]
    if sys.platform == "win32" and node_exe:
        node_dir = Path(node_exe).resolve().parent
        for cand in (
            node_dir / "node_modules" / "npm" / "bin" / "npm-cli.js",
            Path(npm_exe).resolve().parent / "node_modules" / "npm" / "bin" / "npm-cli.js" if npm_exe else None,
        ):
            if cand is not None and cand.is_file():
                return [node_exe, str(cand), *base_args, pkg], pkg
    return [npm_exe or "npm", *base_args, pkg], pkg


def _npm_command_line(cmd: list[str]) -> list[str] | str:
    # Wrap Windows .cmd/.bat shims via cmd.exe /d /s /c "..." and explicitly quote every
    # argument (except short ASCII flags) so BOTH spaced paths AND cmd.exe metacharacters
    # like '^' in spaceless paths (e.g. C:\Users\Ab^Cd\Crib) survive intact.
    if sys.platform == "win32" and cmd[0].lower().endswith((".cmd", ".bat")):
        parts: list[str] = []
        for idx, arg in enumerate(cmd):
            s = str(arg)
            if idx == 0 or not re.fullmatch(r"[A-Za-z0-9._/-]+", s):
                escaped = s.replace('"', '\\"')
                parts.append(f'"{escaped}"')
            else:
                parts.append(s)
        inner = " ".join(parts)
        return f'cmd.exe /d /s /c "{inner}"'
    return cmd


def cmd_setup_renderer(args: argparse.Namespace) -> int:
    """Install playwright-core into a trusted user-level cache dir (dry-run by default; --apply executes npm)."""
    apply = _exclusive_mode(args)
    target_dir = _trusted_user_renderer_dir()
    npm_exe = shutil.which("npm")
    node_exe = shutil.which("node")
    cmd, pkg_spec = _npm_install_cmd(node_exe, npm_exe, target_dir)
    command = _npm_command_line(cmd)
    out: dict[str, Any] = {
        "stage": "setup-renderer",
        "mode": "apply" if apply else "dry-run",
        "target_dir": str(target_dir),
        "node": node_exe,
        "npm": npm_exe,
        "package": pkg_spec,
        "command": command if isinstance(command, str) else " ".join(cmd),
        "already_installed": (target_dir / "node_modules" / "playwright-core" / "package.json").is_file(),
    }
    if not apply:
        out["hint"] = "预览模式未执行安装；确认后追加 --apply 将 playwright-core 安装到用户级受信任缓存目录（不改动系统目录或工作区）。"
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 0
    if not npm_exe or not node_exe:
        out["ok"] = False
        out["error"] = "未检测到 Node.js / npm，请先安装 Node.js 20+（或直接使用纯 Python 模式 draft --html-only + final --confirmed --html-only）。"
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return 1
    target_dir.mkdir(parents=True, exist_ok=True)
    proc = _cli_attr("subprocess", subprocess).run(command, capture_output=True, text=True, encoding="utf-8", errors="replace")
    out["ok"] = proc.returncode == 0
    out["returncode"] = proc.returncode
    if proc.returncode != 0:
        out["stderr"] = (proc.stderr or proc.stdout).strip()[:800]
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if proc.returncode == 0 else 1
