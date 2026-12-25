"""Top-level ``pockettrip`` CLI entry point delegating to travel_cli."""
from __future__ import annotations

import os
from pathlib import Path
import sys

from pockettrip import __version__


def _ensure_utf8_stdio() -> None:
    """Force UTF-8 stdout/stderr when supported so Windows redirected cp1252 pipes never fail on Unicode CLI output."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _scripts_dir() -> Path:
    """Resolve trusted PocketTrip scripts strictly from the package/checkout tree (never from Path.cwd())."""
    pkg_dir = Path(__file__).resolve().parent
    for cand in (
        pkg_dir.parent / ".agents" / "skills" / "travel-planner" / "scripts",
        pkg_dir / "_bundled" / "scripts",
    ):
        if cand.is_dir() and (cand / "travel_cli.py").is_file():
            return cand
    raise RuntimeError(
        "PocketTrip scripts directory not found in repository checkout or installed wheel resources."
    )


def _extract_global_flags(argv: list[str]) -> tuple[str | None, bool, list[str]]:
    """Extract leading global flags (-V/--version, -w/--workspace) strictly before the subcommand."""
    workspace: str | None = None
    show_version = False
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in ("-V", "--version"):
            show_version = True
            i += 1
            continue
        if tok in ("-w", "--workspace") and i + 1 < len(argv):
            workspace = argv[i + 1]
            i += 2
            continue
        if tok.startswith("--workspace="):
            workspace = tok.split("=", 1)[1]
            i += 1
            continue
        break
    return workspace, show_version, argv[i:]


def main(argv: list[str] | None = None) -> None:
    _ensure_utf8_stdio()
    raw_args = list(sys.argv[1:] if argv is None else argv)
    workspace, show_version, rest = _extract_global_flags(raw_args)
    if show_version and not rest:
        print(f"pockettrip {__version__}")
        return
    if workspace:
        # Preserve the exact lexical absolute path (do NOT resolve symlinks/junctions here)
        # so boundary.RAW_PROJECT_ROOT can detect and reject linked workspace roots consistently.
        os.environ["POCKETTRIP_HOME"] = os.path.abspath(os.path.expanduser(workspace))

    sdir = str(_scripts_dir())
    if sdir not in sys.path:
        sys.path.insert(0, sdir)

    import travel_cli

    prev_argv = sys.argv
    try:
        sys.argv = ["pockettrip", *rest]
        travel_cli.main()
    finally:
        sys.argv = prev_argv


if __name__ == "__main__":
    main()
