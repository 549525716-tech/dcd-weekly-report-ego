#!/usr/bin/env python3
"""Portable local entrypoints. Browser actions remain with the scoped Ego agent.

No credentials, browser launch, site API writes or silent installation occurs here.
"""
from __future__ import annotations

import argparse
import copy
from datetime import date, datetime, timedelta
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from urllib.parse import urlparse, urlunparse
import zipfile
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills/prepare-dcd-weekly-report"
SCRIPTS = SKILL / "scripts"
sys.path.insert(0, str(SCRIPTS))
from validate_profile import validate
from resolve_report_period import resolve

TOP_FILES = {"README.md", "AGENTS.md", ".gitignore", "requirements.txt", "VERSION"}
TOP_DIRS = {"config", "docs", "tools", "tests", "skills", ".github"}
EXTENSIONS = {".py", ".mjs", ".md", ".json", ".yaml", ".yml", ".txt"}


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_new(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
        out.write("\n")


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def report_url(value):
    p = urlparse(value.strip())
    if (p.scheme != "https" or not re.fullmatch(r"(?:[a-z0-9-]+\.)+feishu\.cn", p.hostname or "")
            or p.username or p.password or p.port or not re.fullmatch(r"/(wiki|docx)/[A-Za-z0-9]+", p.path)):
        raise ValueError("请输入本人的 HTTPS 飞书 wiki/docx 周报链接；不可使用短链、登录链接或表格链接")
    return urlunparse((p.scheme, p.netloc, p.path, "", "", ""))


def checked_profile(path):
    profile = load(path)
    errors = validate(profile)
    if errors:
        raise ValueError("; ".join(errors))
    return profile


def init_profile(owner, url, output, defaults=None):
    owner = owner.strip()
    if not owner or len(owner) > 80 or any(x in owner for x in "<>/\\\n\r\t"):
        raise ValueError("负责人姓名为空或包含无效字符")
    url = report_url(url)
    defaults = copy.deepcopy(defaults or load(ROOT / "config/team-defaults.json"))
    identity = hashlib.sha256((owner + "\0" + url).encode()).hexdigest()[:16]
    # All personal policy scopes are freshly bound; no original user's state is copied.
    profile = {
        "profile_version": 1,
        "subject": {"owner": owner, "owner_aliases": [], "region": defaults["region"], "timezone": defaults["timezone"]},
        "documents": {**defaults["documents"], "weekly_report": {"title": f"{defaults['region']}新周报 {owner}", "url": url}},
        "dashboards": defaults["dashboards"],
        "template": {"id": "weekly-2026-10-v2", "layout_reference": "config/weekly-template-v2.json",
            "daily_vehicle_policy": "required_source_backed", "independent_paid_policy": "required_source_backed",
            "source_backed_policy_scope": {"owner": owner, "report_url": url,
                "authorization_ref": "profile-enrollment:shared-workflow; live writes require current run authorization"},
            "commercial_daily_growth_basis": "monthly_daily_average", "annual_baseline_rule": "prior_year_12_31"},
        "automation_rules": {"scope": {"owner": owner, "report_url": url},
            "evidence_ref": "team-defaults:planning-only-not-observed-facts", "values": defaults["planning_defaults"]},
        "files": {"download_dir": f".inputs/{identity}", "output_dir": f".runs/{identity}"},
        "browser": {"provider": "ego-lite", "new_space_per_task": True, "reuse_space_for_resume": True},
        "delivery": {"mode": "independent_copy", "source_readonly": True, "require_distinct_sheet_tokens": True},
        "team_defaults_version": defaults["version"],
    }
    errors = validate(profile)
    if errors:
        raise ValueError("; ".join(errors))
    save_new(output, profile)
    return {"status": "CONFIGURED_NOT_EXECUTED", "profile": str(output), "owner": owner,
            "source_report": url, "live_write_authorized": False}


def default_cutoff():
    today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    return today - timedelta(days=(today.weekday() - 4) % 7)


def plan_run(profile, cutoff, previous=None, defaults=None):
    previous = previous or cutoff - timedelta(days=7)
    if cutoff.weekday() != 4 or previous != cutoff - timedelta(days=7):
        raise ValueError("标准周报必须使用相邻两个周五；特殊日期需单独明确授权流程，不能静默改期")
    defaults = defaults or load(ROOT / "config/team-defaults.json")
    period = resolve(cutoff, previous)
    month = cutoff.strftime("%Y-%m")
    source = defaults["monthly_target_sources"].get(month)
    if source and source.get("month") != month:
        raise ValueError("月任务注册表键与来源月份不一致")
    checks = []
    if source is None:
        checks.append({"scope": "monthly_targets", "status": "NEEDS_CURRENT_MONTH_SOURCE_OR_VERIFIED_SAME_MONTH_TARGETS",
                       "message": "同月已核目标保持；新月首期向管理员索取当前月任务链接一次，其他取数可继续"})
    owner = profile["subject"]["owner"]
    return {"status": "PLANNED_NOT_EXECUTED", "owner": owner, "period": period,
        "source_report": profile["documents"]["weekly_report"], "delivery_mode": "independent_copy",
        "monthly_targets_source": source, "source_issues": checks,
        "operating_report_files": [defaults["operating_reports"]["file_pattern"].replace("{YYYYMMDD}", value.replace("-", ""))
            for value in (period["previous_cutoff_date"], period["cutoff_date"])],
        "dashboard_windows": {"promotion_income_mtd": [period["month_start_date"], period["cutoff_date"]],
            "independent_paid_mtd": [period["month_start_date"], period["cutoff_date"]],
            "weekly": [(date.fromisoformat(period["previous_cutoff_date"]) + timedelta(days=1)).isoformat(), period["cutoff_date"]],
            "daily_vehicle_current": [period["month_start_date"], period["cutoff_date"]],
            "daily_vehicle_previous": [date.fromisoformat(period["previous_cutoff_date"]).replace(day=1).isoformat(), period["previous_cutoff_date"]],
            "daily_vehicle_last_month": [date.fromisoformat(period["previous_month_end_date"]).replace(day=1).isoformat(), period["previous_month_end_date"]]},
        "browser": profile["browser"], "required": ["comparison_excel", "native_copy", "vehicle", "daily_vehicle", "commercial",
            "independent_paid_and_merchant_details", "next_week_plan", "attainment_vehicle", "attainment_promotion", "drop_review", "inventory_decline_review", "save_and_reload_readback", "control_closeout"],
        "excluded": ["post_link", "valid_package_query"], "live_write_authorized": False}


def bind_copy(profile, evidence, evidence_path):
    """Rebind all scoped contracts only after a real copy observation.

    This validates the supplied observation, not proof that an observation was made.
    The browser agent must supply actual tool evidence, never generated expectations.
    """
    source = report_url(profile["documents"]["weekly_report"]["url"])
    target = report_url(evidence["copy_url"])
    if evidence.get("source_url") != source or source == target:
        raise ValueError("副本必须与配置母版不同且来源必须精确匹配")
    if urlparse(source).hostname != urlparse(target).hostname:
        raise ValueError("副本与来源必须同租户")
    for key in ("source_root_id", "copy_root_id", "source_revision_before", "source_revision_after", "observation_ref", "authorization_ref"):
        if not isinstance(evidence.get(key), str) or not evidence[key].strip():
            raise ValueError(f"缺少真实副本证据: {key}")
    if evidence["source_root_id"] == evidence["copy_root_id"]:
        raise ValueError("副本根记录与原文相同")
    if evidence["source_revision_before"] != evidence["source_revision_after"]:
        raise ValueError("复制期间母版版本变化，必须审计来源，不能写入")
    if not re.search(r"副本|sandbox|test[ _-]*copy", evidence.get("copy_title", ""), re.I):
        raise ValueError("交付标题须明确副本身份")
    pairs = evidence.get("sheet_pairs")
    count = evidence.get("source_sheet_count")
    source_tokens = evidence.get("source_sheet_tokens")
    if not isinstance(pairs, list) or type(count) is not int or count < 1 or len(pairs) != count:
        raise ValueError("需要完整嵌入表映射和真实表数量")
    if (not isinstance(source_tokens, list) or len(source_tokens) != count
            or any(not isinstance(x, str) or not x.strip() for x in source_tokens)
            or len(set(source_tokens)) != count):
        raise ValueError("需要真实来源嵌入表完整 token 集合")
    originals, copies = [], []
    for item in pairs:
        for key in ("source_token", "copy_token", "source_revision_before", "source_revision_after"):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ValueError("嵌入表证据不完整")
        if item["source_revision_before"] != item["source_revision_after"]:
            raise ValueError("源嵌入表发生变化")
        originals.append(item["source_token"])
        copies.append(item["copy_token"])
    if set(originals) & set(copies) or len(set(copies)) != len(copies) or len(set(originals)) != len(originals):
        raise ValueError("副本嵌入表 token 仍关联源表或重复")
    if set(originals) != set(source_tokens):
        raise ValueError("副本映射没有覆盖来源的完整表集合")
    result = copy.deepcopy(profile)
    result["documents"]["weekly_report"] = {"title": evidence["copy_title"], "url": target}
    result["template"]["source_backed_policy_scope"] = {"owner": profile["subject"]["owner"], "report_url": target,
        "authorization_ref": evidence["authorization_ref"]}
    result["automation_rules"]["scope"]["report_url"] = target
    result["copy_provenance"] = {"source_url": source, "source_root_id": evidence["source_root_id"],
        "copy_root_id": evidence["copy_root_id"], "evidence_path": str(Path(evidence_path).resolve()),
        "evidence_sha256": digest(evidence_path), "source_readonly": True,
        "authorized_copy_url": target, "authorization_ref": evidence["authorization_ref"]}
    errors = validate(result)
    if errors:
        raise ValueError("; ".join(errors))
    return result


def verify_snapshot(path, owner, expected_date):
    from weekly_template_v2 import extract_snapshot
    snapshot = extract_snapshot(path, owner=owner)
    if not snapshot["records"]:
        raise ValueError("数据中找不到该负责人；不能生成全零周报")
    if any(r["inventory"] is None for r in snapshot["records"]):
        raise ValueError("车源字段有缺失，不能当作0")
    filename_dates = re.findall(r"(?<!\d)(20\d{2})-?(\d{2})-?(\d{2})(?!\d)", Path(path).name)
    observed_dates = set(snapshot["source_dates"]) | {"-".join(parts) for parts in filename_dates}
    if observed_dates != {expected_date}:
        raise ValueError(f"快照日期不匹配或无日期证据：期望{expected_date}，实际{sorted(observed_dates)}")
    return snapshot


def doctor():
    node = shutil.which("node")
    ego = shutil.which("ego-browser")
    fallback = Path.home() / ".local/bin/ego-browser"
    if ego is None and fallback.is_file():
        ego = str(fallback)
    node_version = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip() if node else None
    checks = {"python_3_11_plus": sys.version_info >= (3, 11), "posix_fcntl": os.name == "posix",
        "openpyxl": importlib.util.find_spec("openpyxl") is not None,
        "node_22_plus": bool(node_version and int(node_version.lstrip("v").split(".")[0]) >= 22),
        "ego_cli_present": bool(ego)}
    return {"status": "LOCAL_READY" if all(checks.values()) else "LOCAL_DEPENDENCY_MISSING", "checks": checks,
        "ego_executable": ego, "node_version": node_version, "browser_connection": "NOT_CHECKED",
        "site_permissions": "NOT_CHECKED", "note": "本地队列依赖 POSIX fcntl；Windows 尚未适配。此命令不安装、不登录、不接管。"}


def package_files(root=ROOT):
    manifest_path = root / "config/release-files.json"
    approved = load(manifest_path).get("files")
    if (not isinstance(approved, list) or not approved or len(set(approved)) != len(approved)
            or any(not isinstance(x, str) or Path(x).is_absolute() or ".." in Path(x).parts for x in approved)):
        raise ValueError("发布文件清单无效")
    approved = set(approved)
    result = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if rel.parts[0] not in TOP_FILES | TOP_DIRS:
            continue
        if any(p.lower() in {"__pycache__", "node_modules", ".venv", ".runs", ".inputs", "inputs", "outputs", "downloads", "archive", "archives", "归档"} for p in rel.parts):
            continue
        if path.is_symlink():
            raise ValueError(f"拒绝发布符号链接: {rel}")
        if not path.is_file() or (len(rel.parts) > 1 and path.suffix not in EXTENSIONS):
            continue
        if rel.as_posix() not in approved:
            raise ValueError(f"新增文件尚未通过发布清单审查: {rel}")
        if path.name.startswith("report-profile") and path.name != "report-profile.example.json":
            raise ValueError(f"拒绝发布个人配置: {rel}")
        content = path.read_text(encoding="utf-8")
        # Build forbidden strings in parts so scanner source is not its own fixture.
        banned = ["/Users/" + "MR/", "贺" + "文杰", "贺" + "先生"]
        if any(x in content for x in banned):
            raise ValueError(f"作者个人信息未清理: {rel}")
        if re.search(r"(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,}|-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----)", content):
            raise ValueError(f"疑似密钥: {rel}")
        result.append(path)
    if {p.relative_to(root).as_posix() for p in result} != approved:
        raise ValueError("发布清单中的文件缺失或包含不允许发布的文件")
    return result


def package(output):
    output = Path(output)
    if output.exists():
        raise ValueError("拒绝覆盖已有发布包；指定新文件名")
    files = package_files()
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "x", zipfile.ZIP_DEFLATED) as archive:
        for path in files:
            archive.write(path, "dcd-weekly-report-ego/" + path.relative_to(ROOT).as_posix())
        manifest = {path.relative_to(ROOT).as_posix(): digest(path) for path in files}
        archive.writestr("dcd-weekly-report-ego/PACKAGE-MANIFEST.json", json.dumps(manifest, ensure_ascii=False, indent=2))
    return {"status": "PACKAGED", "path": str(output.resolve()), "files": len(files), "sha256": digest(output),
            "contains_team_internal_links": True, "visibility": "PRIVATE_ONLY"}


def verify(output):
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, WEEKLY_TEST_PYTHON=sys.executable, PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1")
    env.pop("PYTHONPATH", None)
    env["WEEKLY_REPLAY_FIXTURE"] = str(output / "private-replay-not-bundled")
    env["WEEKLY_COMPLETED_PARENT_FIXTURE"] = str(output / "private-parent-not-bundled")
    commands = [
        ("portable", [sys.executable, "-m", "unittest", "discover", "-s", str(ROOT / "tests"), "-v"], ROOT),
        ("python_engine", [sys.executable, "-m", "unittest", "discover", "-p", "test_*.py", "-v"], SCRIPTS),
        ("node_engine", [shutil.which("node") or "node", "--test", "test_weekly_ui_executor.mjs", "test_weekly_safe_screenshot.mjs", "test_batch_readback.mjs", "test_weekly_ego_adapter.mjs", "test_weekly_ui_focus.mjs", "test_resume_sender_bridge.mjs"], SCRIPTS),
    ]
    rows = []
    for name, command, cwd in commands:
        began = time.monotonic()
        try:
            r = subprocess.run(command, cwd=cwd, env=env, capture_output=True, text=True, timeout=180)
            log = r.stdout + r.stderr
            (output / f"{name}.log").write_text(log, encoding="utf-8")
            counts = re.search(r"Ran (\d+) tests", log) or re.search(r"# tests (\d+)", log)
            skipped = re.search(r"skipped=(\d+)", log) or re.search(r"# skipped (\d+)", log)
            rows.append({"suite": name, "returncode": r.returncode, "tests": int(counts[1]) if counts else None,
                "skipped": int(skipped[1]) if skipped else 0, "seconds": round(time.monotonic() - began, 2)})
        except (subprocess.TimeoutExpired, OSError) as exc:
            rows.append({"suite": name, "returncode": -1, "error": type(exc).__name__, "seconds": round(time.monotonic()-began, 2)})
    package_files()
    result = {"status": "FAIL" if any(r["returncode"] for r in rows) else "PASS_OFFLINE_WITH_ARCHIVE_SKIPS",
              "suites": rows, "live_writes": 0, "live_full_week_acceptance": "NOT_RUN",
              "skip_reason": "Private historical browser evidence is deliberately not distributed; inspect logs for exact skipped tests."}
    (output / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    init = subs.add_parser("init", help="仅姓名+本人的周报母版链接；拒绝覆盖已有配置")
    init.add_argument("--owner", required=True)
    init.add_argument("--weekly-report-url", required=True)
    init.add_argument("--output", type=Path, default=ROOT / "report-profile.json")
    subs.add_parser("doctor", help="只检查依赖；不安装或接管")
    plan = subs.add_parser("plan", help="冻结周五/MTD窗口、来源和交付清单；不写飞书")
    compare = subs.add_parser("compare", help="按本配置负责人生成对比Excel；不写飞书")
    bind = subs.add_parser("bind-copy", help="核验实际副本证据，生成绑定副本的执行profile")
    for p in (plan, compare, bind):
        p.add_argument("--profile", type=Path, default=ROOT / "report-profile.json")
    for p in (plan, compare):
        p.add_argument("--cutoff", type=date.fromisoformat, default=None)
        p.add_argument("--previous-cutoff", type=date.fromisoformat)
        p.add_argument("--output", type=Path)
    compare.add_argument("--last-input", type=Path, required=True)
    compare.add_argument("--curr-input", type=Path, required=True)
    bind.add_argument("--evidence", type=Path, required=True)
    bind.add_argument("--output", type=Path, required=True)
    test = subs.add_parser("verify", help="本地回归；不等于飞书现场验收")
    test.add_argument("--output", type=Path, default=ROOT / ".runs/verification")
    pack = subs.add_parser("package", help="白名单打包，不含个人配置/数据/截图/登录状态")
    pack.add_argument("--output", type=Path, default=ROOT / "dist/dcd-weekly-report-ego.zip")
    engine = subs.add_parser("engine", help="显式绑定执行profile调用原队列；不启动浏览器")
    engine.add_argument("--profile", type=Path, required=True)
    engine.add_argument("script", choices=["run_weekly_batch.py", "weekly_execution_runtime.py", "validate_live_run_ledger.py"])
    engine.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    if args.action == "init":
        result = init_profile(args.owner, args.weekly_report_url, args.output)
    elif args.action == "doctor":
        result = doctor()
    elif args.action == "package":
        result = package(args.output)
    elif args.action == "verify":
        result = verify(args.output)
    elif args.action == "engine":
        profile = checked_profile(args.profile)
        proof = profile.get("copy_provenance", {})
        if (proof.get("authorized_copy_url") != profile["documents"]["weekly_report"]["url"]
                or proof.get("source_readonly") is not True
                or digest(proof["evidence_path"]) != proof.get("evidence_sha256")):
            raise ValueError("必须使用 bind-copy 生成的有效执行配置")
        env = dict(os.environ, WEEKLY_EXECUTION_PROFILE=str(args.profile.resolve()),
                   WEEKLY_EXECUTION_PROFILE_SHA256=digest(args.profile))
        command = [sys.executable, str(SCRIPTS / args.script), *args.arguments]
        if args.script == "validate_live_run_ledger.py":
            command += ["--profile", str(args.profile.resolve())]
        return subprocess.run(command, env=env).returncode
    elif args.action == "bind-copy":
        result = bind_copy(checked_profile(args.profile), load(args.evidence), args.evidence)
        save_new(args.output, result)
        result = {"status": "COPY_PROFILE_BOUND_NOT_WRITTEN", "output": str(args.output)}
    else:
        profile = checked_profile(args.profile)
        cutoff = args.cutoff or default_cutoff()
        result = plan_run(profile, cutoff, args.previous_cutoff)
        if args.action == "plan":
            if args.output:
                save_new(args.output, result)
        else:
            from build_zhoubao_report import build_report, execution_manifest
            target = args.output or ROOT / profile["files"]["output_dir"] / cutoff.isoformat() / "comparison.xlsx"
            if target.exists() or target.with_suffix(".manifest.json").exists():
                raise ValueError("已有对比表不覆盖；核验复用或另指定文件")
            if args.last_input.resolve() == args.curr_input.resolve():
                raise ValueError("不能用同一个文件冒充两期快照")
            verify_snapshot(args.last_input, profile["subject"]["owner"], result["period"]["previous_cutoff_date"])
            verify_snapshot(args.curr_input, profile["subject"]["owner"], result["period"]["cutoff_date"])
            target.parent.mkdir(parents=True, exist_ok=True)
            began = time.monotonic()
            summary = build_report(None, target, profile["subject"]["owner"], args.last_input, args.curr_input)
            manifest = execution_manifest(target, profile["subject"]["owner"], cutoff.isoformat(), include_inventory_decline=True)
            manifest["input_provenance"] = {"previous": {"path": str(args.last_input.resolve()), "sha256": digest(args.last_input)},
                "current": {"path": str(args.curr_input.resolve()), "sha256": digest(args.curr_input)}, "period": result["period"]}
            save_new(target.with_suffix(".manifest.json"), manifest)
            result = {"status": "COMPARISON_BUILT_NOT_PUBLISHED", "output": str(target.resolve()),
                      "summary": summary, "seconds": round(time.monotonic()-began, 2)}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if result.get("status") in {"FAIL", "LOCAL_DEPENDENCY_MISSING"}:
        return 1
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, FileExistsError, FileNotFoundError) as exc:
        print(json.dumps({"status": "BLOCKED", "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        raise SystemExit(2)
