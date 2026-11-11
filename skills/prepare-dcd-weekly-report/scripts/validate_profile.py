#!/usr/bin/env python3
"""Validate a portable weekly-report profile before live browser work."""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path
from urllib.parse import urlparse


PLACEHOLDER_MARKERS = ("<填写", "<必填", "example.", "待填写")


def is_placeholder(value: object) -> bool:
    text = str(value or "").strip()
    return not text or any(marker in text for marker in PLACEHOLDER_MARKERS)


def get_path(data: dict, dotted: str) -> object:
    value: object = data
    for key in dotted.split("."):
        if not isinstance(value, dict) or key not in value:
            return None
        value = value[key]
    return value


def validate(data: dict) -> list[str]:
    errors: list[str] = []
    if data.get("profile_version") != 1:
        errors.append("profile_version must equal 1")
    template = data.get("template")
    if template is not None:
        if not isinstance(template, dict) or template.get("id") not in {"weekly-legacy-v1", "weekly-2026-10-v2"}:
            errors.append("template.id must identify a supported, inspected template")
        elif template["id"] == "weekly-2026-10-v2":
            for key in ("daily_vehicle_policy", "independent_paid_policy"):
                if template.get(key, "preserve_no_write") not in {"preserve_no_write", "required_source_backed"}:
                    errors.append(f"template.{key}: unsupported source-backed update policy")
            if any(template.get(k) == "required_source_backed" for k in ("daily_vehicle_policy", "independent_paid_policy")):
                scope = template.get("source_backed_policy_scope", {})
                if (scope.get("owner") != get_path(data, "subject.owner")
                        or scope.get("report_url") != get_path(data, "documents.weekly_report.url")
                        or not isinstance(scope.get("authorization_ref"), str) or not scope["authorization_ref"].strip()):
                    errors.append("source-backed policies require same-owner/report scoped authorization")
            if template.get("commercial_daily_growth_basis", "monthly_daily_average") != "monthly_daily_average":
                errors.append("template commercial growth must subtract monthly daily average for all three rows")

    for dotted in ("subject.owner", "subject.region", "subject.timezone"):
        if is_placeholder(get_path(data, dotted)):
            errors.append(f"{dotted} is required and must not be a placeholder")

    weekly_url = str(get_path(data, "documents.weekly_report.url") or "").strip()
    parsed = urlparse(weekly_url)
    if is_placeholder(weekly_url) or parsed.scheme not in {"http", "https"} or not parsed.netloc:
        errors.append("documents.weekly_report.url is required and must be the recipient's valid http(s) URL")

    for key in ("commercial", "attainment_plan", "drop_review"):
        title = get_path(data, f"documents.{key}.title")
        url = get_path(data, f"documents.{key}.url")
        if is_placeholder(title) and is_placeholder(url):
            errors.append(f"documents.{key} requires a non-placeholder title or URL")

    dashboard_title = get_path(data, "dashboards.promotion_income.title")
    dashboard_url = get_path(data, "dashboards.promotion_income.url")
    if is_placeholder(dashboard_title) and is_placeholder(dashboard_url):
        errors.append("dashboards.promotion_income requires a title or URL")
    return errors


def load_profile(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Unable to read profile {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise SystemExit("Profile root must be a JSON object")
    return value


def run_self_test() -> None:
    valid = {
        "profile_version": 1,
        "subject": {"owner": "测试负责人", "region": "测试区域", "timezone": "Asia/Shanghai"},
        "documents": {
            "weekly_report": {"title": "测试周报", "url": "https://tenant.feishu.cn/docx/abc123"},
            "commercial": {"title": "测试商业化", "url": ""},
            "attainment_plan": {"title": "测试周达成", "url": ""},
            "drop_review": {"title": "测试掉签复盘", "url": ""},
        },
        "dashboards": {"promotion_income": {"title": "推广监控看板", "url": ""}},
    }
    assert validate(valid) == []
    invalid = json.loads(json.dumps(valid, ensure_ascii=False))
    invalid["subject"]["owner"] = "<填写负责人姓名>"
    invalid["documents"]["weekly_report"]["url"] = "<必填：填写链接>"
    invalid_errors = validate(invalid)
    assert any("subject.owner" in item for item in invalid_errors)
    assert any("weekly_report.url" in item for item in invalid_errors)
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "profile.json"
        path.write_text(json.dumps(valid, ensure_ascii=False), encoding="utf-8")
        assert validate(load_profile(path)) == []
    print("2 profile cases passed")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate a weekly-report runtime profile.")
    parser.add_argument("profile", type=Path, nargs="?")
    parser.add_argument("--self-test", action="store_true")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    if args.self_test:
        run_self_test()
        return
    if args.profile is None:
        raise SystemExit("A profile path is required unless --self-test is used")
    path = args.profile.expanduser().resolve()
    errors = validate(load_profile(path))
    if errors:
        print("Profile validation failed:")
        for error in errors:
            print(f"- {error}")
        raise SystemExit(1)
    print(f"Profile valid: {path}")


if __name__ == "__main__":
    main()
