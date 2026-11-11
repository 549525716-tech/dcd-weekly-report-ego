#!/usr/bin/env python3
"""Create a recipient-owned runtime profile for the weekly-report skill."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def build_profile(args: argparse.Namespace) -> dict:
    region = args.region.strip()
    owner = args.owner.strip()
    return {
        "profile_version": 1,
        "subject": {
            "owner": owner,
            "owner_aliases": [],
            "region": region,
            "timezone": args.timezone,
        },
        "documents": {
            "weekly_report": {
                "title": args.weekly_report_title or f"{region}新周报 {owner}",
                "url": args.weekly_report_url,
            },
            "commercial": {
                "title": args.commercial_title or f"{region}商业化&推广包",
                "url": args.commercial_url,
                "sheet": args.commercial_sheet,
            },
            "attainment_plan": {
                "title": args.attainment_title or f"{region}周达成规划",
                "url": args.attainment_url,
                "vehicle_sheet": args.vehicle_sheet,
                "promotion_sheet": args.promotion_sheet,
            },
            "drop_review": {
                "title": args.drop_review_title or f"{region}掉签商家复盘",
                "url": args.drop_review_url,
                "sheet": args.drop_review_sheet,
            },
        },
        "dashboards": {
            "promotion_income": {
                "title": args.promotion_dashboard_title,
                "url": args.promotion_dashboard_url,
                "tab": args.promotion_dashboard_tab,
                "owner_filter": args.promotion_owner_filter,
            }
        },
        "files": {
            "download_dir": args.download_dir,
            "output_dir": args.output_dir,
        },
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Create a portable weekly-report profile.")
    parser.add_argument("--owner", required=True, help="Report subject / C2 owner")
    parser.add_argument("--region", required=True, help="Region label used by the recipient")
    parser.add_argument("--weekly-report-url", required=True, help="Recipient's own Feishu weekly-report document URL")
    parser.add_argument("--weekly-report-title", default="")
    parser.add_argument("--timezone", default="Asia/Shanghai")
    parser.add_argument("--commercial-title", default="")
    parser.add_argument("--commercial-url", default="")
    parser.add_argument("--commercial-sheet", default="")
    parser.add_argument("--attainment-title", default="")
    parser.add_argument("--attainment-url", default="")
    parser.add_argument("--vehicle-sheet", default="主城车源")
    parser.add_argument("--promotion-sheet", default="营销包")
    parser.add_argument("--drop-review-title", default="")
    parser.add_argument("--drop-review-url", default="")
    parser.add_argument("--drop-review-sheet", default="")
    parser.add_argument("--promotion-dashboard-title", default="推广监控看板")
    parser.add_argument("--promotion-dashboard-url", default="")
    parser.add_argument("--promotion-dashboard-tab", default="核心指标")
    parser.add_argument("--promotion-owner-filter", default="BD")
    parser.add_argument("--download-dir", default="~/Downloads")
    parser.add_argument("--output-dir", default="./outputs")
    parser.add_argument("--output", type=Path, default=Path("report-profile.json"))
    parser.add_argument("--force", action="store_true", help="Overwrite an existing output file")
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    output = args.output.expanduser().resolve()
    if output.exists() and not args.force:
        raise SystemExit(f"Refusing to overwrite existing profile: {output}; pass --force to replace it")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(build_profile(args), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
