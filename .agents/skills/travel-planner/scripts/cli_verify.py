"""Offline 4-viewport Playwright QA audit bound to Final Build Manifest & Verify Receipt."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from typing import Any

from boundary import PROJECT_ROOT, assert_trip_file
from cli_layout import (
    VERIFY_CJS,
    _FALLBACK_REQUIRED_VERIFY_CODES,
    _cli_attr,
    _resolve_handbook_html_path,
    _validate_verify_report_structure,
)


def _parse_verify_stdout(text: str) -> dict[str, Any] | None:
    raw = (text or "").strip()
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        start = raw.find("{")
        if start >= 0:
            try:
                data = json.loads(raw[start:])
                return data if isinstance(data, dict) else None
            except json.JSONDecodeError:
                return None
    return None


def cmd_verify(args: argparse.Namespace) -> int:
    import gate as gate_mod
    from gate import (
        SourceDigestError,
        build_manifest_path,
        check_source_against_manifest,
        describe_source_errors,
        file_sha256,
        freeze_source_digest,
        record_verify_receipt,
        record_verify_receipt_checked,
        verify_build_manifest_match,
    )

    eff_assert_trip = _cli_attr("assert_trip_file", assert_trip_file)
    eff_resolve_hb = _cli_attr("_resolve_handbook_html_path", _resolve_handbook_html_path)
    resolved = eff_assert_trip(args.trip, allow_cache=args.allow_cache)
    trip_dir = resolved.parent
    handbook_path = eff_resolve_hb(
        trip_dir,
        explicit_html=args.html,
        trip_path=resolved,
        allow_cache=args.allow_cache,
    )
    if not handbook_path.is_file():
        print(f"错误：找不到定稿手册 {handbook_path}，请先执行 final 定稿。", file=sys.stderr)
        return 1
    node = shutil.which("node")
    if not node:
        print("错误：找不到 Node.js，无法执行离线浏览器验收。", file=sys.stderr)
        return 1

    # 1) Pre-check (fail-closed): freeze on-disk source digest + verify Build Manifest & source match
    try:
        frozen_source = freeze_source_digest(resolved)
    except SourceDigestError as exc:
        print(f"验收阻断：{exc}", file=sys.stderr)
        return 5

    manifest_path = build_manifest_path(trip_dir, "full")
    has_manifest = manifest_path.is_file()
    manifest_info: dict[str, Any] = {"present": has_manifest}
    if not has_manifest:
        frozen_html_sha = file_sha256(handbook_path)
        manifest_info["pre_check"] = "FAIL"
        manifest_info["html_sha256"] = frozen_html_sha
        receipt = record_verify_receipt(
            trip_dir,
            None,
            handbook_path,
            False,
            {"build_manifest_pre_check": False},
            html_sha256=frozen_html_sha,
            manifest_matched=False,
            expected_source=frozen_source,
            source_path=resolved,
        )
        print("验收阻断：找不到定稿构建清单（.review/build-manifest-full.json），请先执行 final 定稿。", file=sys.stderr)
        print(json.dumps({
            "ok": False,
            "stage": "verify",
            "build_manifest": manifest_info,
            "verify_receipt": receipt.relative_to(trip_dir).as_posix(),
            "failures": ["BUILD_MANIFEST_MISSING"],
        }, ensure_ascii=False, indent=2))
        return 5

    pre_ok, pre_reason, pre_det = verify_build_manifest_match(manifest_path, handbook_path, source_path=resolved)
    src_pre_errs = check_source_against_manifest(resolved, manifest_path, frozen=frozen_source)
    frozen_manifest_sha = str((pre_det or {}).get("manifest_sha256") or file_sha256(manifest_path))
    frozen_html_sha = str((pre_det or {}).get("actual_sha256") or file_sha256(handbook_path))
    manifest_info["pre_check"] = "PASS" if (pre_ok and not src_pre_errs) else "FAIL"
    manifest_info["source_pre_check"] = "PASS" if not src_pre_errs else "FAIL"
    manifest_info["manifest_sha256"] = frozen_manifest_sha
    manifest_info["html_sha256"] = frozen_html_sha
    if src_pre_errs:
        manifest_info["source_errors"] = src_pre_errs
    if not pre_ok or src_pre_errs:
        # Preserve intact historical v3 OR v2 verify receipts when an un-upgraded legacy trip hits v4 pre-check
        # (including when --html points to a wrong file: validate against the manifest's own bound handbook!).
        preserve_legacy_ver: int | None = None
        v_rec_path = None
        if not pre_ok and not src_pre_errs and manifest_path.is_file():
            try:
                from boundary import is_within
                from gate import (
                    LEGACY_DIGEST_VERSION,
                    V3_DIGEST_VERSION,
                    check_v2_upgrade,
                    verify_persisted_verify_receipt,
                    verify_receipt_path,
                )
                from schema_model import normalize_trip

                m_raw = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                m_ver_raw = m_raw.get("digest_version") if isinstance(m_raw, dict) else None
                cand_ver = (
                    V3_DIGEST_VERSION
                    if m_ver_raw == V3_DIGEST_VERSION
                    else LEGACY_DIGEST_VERSION
                    if m_ver_raw in (None, LEGACY_DIGEST_VERSION)
                    else None
                )
                if isinstance(m_raw, dict) and cand_ver is not None:
                    files_map = m_raw.get("files") if isinstance(m_raw.get("files"), dict) else {}
                    hb_entry = files_map.get("handbook_html") if isinstance(files_map.get("handbook_html"), dict) else {}
                    bound_rel = str(hb_entry.get("path") or "").strip()
                    bound_html = (trip_dir / bound_rel).resolve() if bound_rel else handbook_path
                    if _cli_attr("is_within", is_within)(bound_html, trip_dir) and bound_html.is_file():
                        leg_raw = json.loads(resolved.read_text(encoding="utf-8-sig"))
                        leg_trip = normalize_trip(leg_raw) if isinstance(leg_raw, dict) else {}
                        leg_ok, _, _ = verify_build_manifest_match(
                            manifest_path,
                            bound_html,
                            trip=leg_trip,
                            source_path=resolved,
                            expected_digest_version=cand_ver,
                        )
                        v_rec_path = verify_receipt_path(trip_dir, "full")
                        if leg_ok and v_rec_path.is_file():
                            vr_ok, _, _ = verify_persisted_verify_receipt(
                                trip_dir,
                                leg_trip,
                                manifest_path,
                                bound_html,
                                v_rec_path,
                                expected_variant="full",
                                expected_digest_version=cand_ver,
                            )
                            if vr_ok:
                                preserve_legacy_ver = cand_ver
                        if preserve_legacy_ver is None and cand_ver == LEGACY_DIGEST_VERSION and v_rec_path.is_file():
                            up_trip = leg_trip
                            if any(
                                isinstance(d, dict) and isinstance(d.get("basemap"), str) and d.get("basemap").strip()
                                for d in (leg_trip.get("days") or [])
                            ):
                                try:
                                    from schema_model import load_trip_with_context

                                    up_trip, _, _ = load_trip_with_context(resolved, allow_cache=args.allow_cache)
                                except Exception:
                                    up_trip = leg_trip
                            ok_v2, _, _ = check_v2_upgrade(trip_dir, up_trip)
                            if not ok_v2 and up_trip is not leg_trip:
                                ok_v2, _, _ = check_v2_upgrade(trip_dir, leg_trip)
                            if ok_v2:
                                preserve_legacy_ver = LEGACY_DIGEST_VERSION
            except (OSError, ValueError, KeyError):
                preserve_legacy_ver = None

        if preserve_legacy_ver is not None and v_rec_path is not None:
            ver_label = f"v{preserve_legacy_ver}"
            fail_code = "HISTORICAL_V3_UPGRADE_REQUIRED" if preserve_legacy_ver == V3_DIGEST_VERSION else "HISTORICAL_V2_UPGRADE_REQUIRED"
            print(
                f"提示：检测到完好的历史 {ver_label} 定稿与验收回执（已保护原回执未覆盖）；如需升级为 v4 重新验收，请先运行 final --confirmed。",
                file=sys.stderr,
            )
            print(json.dumps({
                "ok": False,
                "stage": "verify",
                "historical_v3_preserved": preserve_legacy_ver == V3_DIGEST_VERSION,
                "historical_legacy_preserved": True,
                "historical_digest_version": preserve_legacy_ver,
                "build_manifest": manifest_info,
                "verify_receipt": v_rec_path.relative_to(trip_dir).as_posix(),
                "failures": [fail_code],
                "hint": f"原 {ver_label} 验收回执已保留未覆盖；执行 final --confirmed 升级至 v4 后再运行 verify。",
            }, ensure_ascii=False, indent=2))
            return 5

        receipt = record_verify_receipt(
            trip_dir,
            manifest_path,
            handbook_path,
            False,
            {"build_manifest_pre_check": bool(pre_ok), "source_pre_check": not src_pre_errs},
            manifest_sha256=frozen_manifest_sha,
            html_sha256=frozen_html_sha,
            manifest_matched=bool(pre_ok),
            expected_source=frozen_source,
            source_path=resolved,
        )
        pre_failures: list[str] = []
        if not pre_ok:
            print(f"验收阻断：{pre_reason}", file=sys.stderr)
            pre_failures.append("BUILD_MANIFEST_MISMATCH")
        if src_pre_errs:
            print(f"验收阻断：{describe_source_errors(src_pre_errs)}", file=sys.stderr)
            pre_failures.extend(src_pre_errs)
        print(json.dumps({
            "ok": False,
            "stage": "verify",
            "build_manifest": manifest_info,
            "verify_receipt": receipt.relative_to(trip_dir).as_posix(),
            "failures": pre_failures,
        }, ensure_ascii=False, indent=2))
        return 5

    # 2) Offline multi-viewport browser audit
    verify_env = dict(os.environ)
    verify_env.setdefault("POCKETTRIP_HOME", str(_cli_attr("PROJECT_ROOT", PROJECT_ROOT)))
    proc = _cli_attr("subprocess", subprocess).run([node, str(_cli_attr("VERIFY_CJS", VERIFY_CJS)), str(handbook_path)], capture_output=True, text=True, encoding="utf-8", errors="replace", env=verify_env)
    if proc.stderr.strip():
        print(proc.stderr.strip(), file=sys.stderr)
    summary = _parse_verify_stdout(proc.stdout)
    struct_errs = _validate_verify_report_structure(summary)
    ok = proc.returncode == 0 and bool(summary and summary.get("ok")) and not struct_errs

    # 3) Post-check: Build Manifest, audited HTML, AND on-disk trip.json source must all remain unchanged
    post_ok, post_reason, post_det = verify_build_manifest_match(manifest_path, handbook_path, source_path=resolved)
    if post_ok and (
        not isinstance(post_det, dict)
        or post_det.get("manifest_sha256") != frozen_manifest_sha
        or post_det.get("actual_sha256") != frozen_html_sha
    ):
        post_ok = False
        post_reason = "构建清单或定稿 HTML 在验收期间发生哈希漂移，请重新执行 final 定稿。"
    src_post_errs = check_source_against_manifest(resolved, manifest_path, frozen=frozen_source)
    manifest_info["source_post_check"] = "PASS" if not src_post_errs else "FAIL"
    if src_post_errs:
        manifest_info["source_errors"] = src_post_errs
        print(f"验收阻断：{describe_source_errors(src_post_errs)}", file=sys.stderr)
        ok = False
    manifest_info["post_check"] = "PASS" if (post_ok and not src_post_errs) else "FAIL"
    if not post_ok:
        print(f"验收阻断：{post_reason}", file=sys.stderr)
        ok = False

    manifest_bound_ok = bool(pre_ok and post_ok)
    receipt_path, receipt_data = record_verify_receipt_checked(
        trip_dir,
        manifest_path,
        handbook_path,
        ok,
        summary,
        expected_manifest_sha256=frozen_manifest_sha,
        expected_html_sha256=frozen_html_sha,
        manifest_matched=manifest_bound_ok,
        expected_source=frozen_source,
        source_path=resolved,
    )
    receipt_ok = bool(receipt_data.get("ok"))
    receipt_matched = bool(receipt_data.get("manifest_matched"))
    source_matched = bool(receipt_data.get("source_matched", not src_post_errs))
    if not receipt_matched:
        if post_ok:
            print("验收阻断：签署验收回执时检测到构建清单或定稿 HTML 哈希漂移，请重新执行 final 定稿。", file=sys.stderr)
        manifest_info["post_check"] = "FAIL"
    if not source_matched:
        if not src_post_errs:
            print("验收阻断：签署验收回执时检测到源行程 trip.json 发生变更，请重新执行 final 定稿。", file=sys.stderr)
        manifest_info["source_post_check"] = "FAIL"
        manifest_info["post_check"] = "FAIL"

    if summary is None:
        if proc.stdout.strip():
            print(proc.stdout.strip(), file=sys.stderr)
        summary = {"ok": False, "failures": ["VERIFY_OUTPUT_UNPARSEABLE"]}
    out = dict(summary)
    fails = list(out.get("failures") or [])

    # P0-G1/P0-G defense-in-depth: require structured viewport matrix + every mandatory check code explicitly PASS
    for code in struct_errs:
        receipt_ok = False
        if code not in fails:
            fails.append(code)
    required_codes = tuple(getattr(gate_mod, "REQUIRED_VERIFY_CHECK_CODES", _FALLBACK_REQUIRED_VERIFY_CODES))
    optional_na_codes = set(getattr(gate_mod, "OPTIONAL_NA_VERIFY_CHECK_CODES", ("meal_single_select", "done_auto_group")))
    receipt_summary = receipt_data.get("summary") if isinstance(receipt_data.get("summary"), dict) else {}
    receipt_checks = receipt_summary.get("check_codes") if isinstance(receipt_summary.get("check_codes"), dict) else {}
    for code in required_codes:
        val = receipt_checks.get(code)
        if val == "PASS" or (code in optional_na_codes and val == "NA"):
            continue
        receipt_ok = False
        tag = f"MISSING_CHECK:{code}" if val is None else f"CHECK_FAILED:{code}"
        if tag not in fails:
            fails.append(tag)
    for code, val in receipt_checks.items():
        if val == "FAIL":
            receipt_ok = False
            tag = f"CHECK_FAILED:{code}"
            if tag not in fails:
                fails.append(tag)
    if not receipt_matched and "BUILD_MANIFEST_MISMATCH" not in fails:
        fails.append("BUILD_MANIFEST_MISMATCH")
    if not source_matched:
        for code in (src_post_errs or ["SOURCE_DIGEST_MISMATCH"]):
            if code not in fails:
                fails.append(code)
    out["failures"] = fails
    out["ok"] = receipt_ok
    out["build_manifest"] = manifest_info
    out["verify_receipt"] = receipt_path.relative_to(trip_dir).as_posix()
    print(json.dumps(out, ensure_ascii=False, indent=2))
    if not receipt_matched or not source_matched:
        return 5
    if not receipt_ok:
        return proc.returncode or 1
    return 0
