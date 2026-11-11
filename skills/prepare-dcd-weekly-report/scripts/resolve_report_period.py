#!/usr/bin/env python3
"""Resolve the DCD report month/week tag from an ISO cutoff date."""

from __future__ import annotations

import argparse
import calendar
import json
from datetime import date, timedelta


def resolve(cutoff: date, previous_cutoff: date | None = None) -> dict:
    previous_cutoff = previous_cutoff or cutoff - timedelta(days=7)
    if previous_cutoff >= cutoff:
        raise ValueError("previous cutoff must be earlier than current cutoff")
    days_in_month = calendar.monthrange(cutoff.year, cutoff.month)[1]
    week_index = ((cutoff.day - 1) // 7) + 1
    period_tag = f"{cutoff.month}月W{week_index}"
    progress = cutoff.day / days_in_month * 100
    progress_display = f"{progress:.1f}".rstrip("0").rstrip(".")
    return {
        "cutoff_date": cutoff.isoformat(),
        "previous_cutoff_date": previous_cutoff.isoformat(),
        "crosses_month": (cutoff.year, cutoff.month)
        != (previous_cutoff.year, previous_cutoff.month),
        "report_year": cutoff.year,
        "report_month": cutoff.month,
        "report_week_index": week_index,
        "report_period_tag": period_tag,
        "report_period_key": f"{cutoff.year}-{cutoff.month:02d}-W{week_index}",
        "target_heading": f"{period_tag}-时间进度:{progress_display}%（{cutoff.day}/{days_in_month}）",
        "month_start_date": cutoff.replace(day=1).isoformat(),
        "previous_month_end_date": (cutoff.replace(day=1) - timedelta(days=1)).isoformat(),
        "elapsed_calendar_days": cutoff.day,
        "days_in_month": days_in_month,
        "time_progress_pct": progress,
    }


def self_test() -> None:
    cases = [
        ("2026-08-07", "8月W1", 31, "22.6", True),
        ("2026-08-08", "8月W2", 31, "25.8", False),
        ("2026-08-14", "8月W2", 31, "45.2", False),
        ("2026-08-15", "8月W3", 31, "48.4", False),
        ("2026-08-21", "8月W3", 31, "67.7", False),
        ("2026-08-22", "8月W4", 31, "71", False),
        ("2026-08-28", "8月W4", 31, "90.3", False),
        ("2026-08-29", "8月W5", 31, "93.5", False),
        ("2026-07-31", "7月W5", 31, "100", False),
        ("2026-09-01", "9月W1", 30, "3.3", True),
        ("2026-09-04", "9月W1", 30, "13.3", True),
        ("2026-09-07", "9月W1", 30, "23.3", True),
        ("2026-09-11", "9月W2", 30, "36.7", False),
        ("2026-09-30", "9月W5", 30, "100", False),
        ("2027-01-01", "1月W1", 31, "3.2", True),
        ("2028-02-29", "2月W5", 29, "100", False),
        ("2027-02-28", "2月W4", 28, "100", False),
        ("2028-03-03", "3月W1", 31, "9.7", True),
    ]
    for raw, tag, days, display, crosses_month in cases:
        cutoff = date.fromisoformat(raw)
        actual = resolve(cutoff)
        assert actual["report_year"] == cutoff.year, raw
        assert actual["report_month"] == cutoff.month, raw
        assert actual["report_week_index"] == int(tag.rsplit("W", 1)[1]), raw
        assert actual["elapsed_calendar_days"] == cutoff.day, raw
        assert actual["report_period_key"] == f"{cutoff.year}-{cutoff.month:02d}-W{actual['report_week_index']}", raw
        assert actual["report_period_tag"] == tag, raw
        assert actual["days_in_month"] == days, raw
        assert actual["crosses_month"] is crosses_month, raw
        assert actual["previous_cutoff_date"] == (cutoff - timedelta(days=7)).isoformat(), raw
        assert abs(actual["time_progress_pct"] - cutoff.day / days * 100) < 1e-9, raw
        assert actual["target_heading"] == f"{tag}-时间进度:{display}%（{cutoff.day}/{days}）", raw
    september = resolve(date(2026, 9, 4), date(2026, 8, 28))
    assert september["previous_month_end_date"] == "2026-08-31"
    assert september["month_start_date"] == "2026-09-01"
    assert resolve(date(2027, 1, 1))["previous_month_end_date"] == "2026-12-31"
    assert resolve(date(2028, 3, 3))["previous_month_end_date"] == "2028-02-29"
    for invalid_previous in [date(2026, 9, 4), date(2026, 9, 11)]:
        try:
            resolve(date(2026, 9, 4), invalid_previous)
        except ValueError:
            pass
        else:
            raise AssertionError("non-earlier previous cutoff accepted")
    print(f"{len(cases)} report-period cases plus month-boundary and input checks passed")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cutoff", help="Report cutoff in YYYY-MM-DD format")
    parser.add_argument("--previous-cutoff", help="Verified comparison cutoff; defaults to 7 days earlier")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.cutoff:
        parser.error("--cutoff is required unless --self-test is used")
    try:
        result = resolve(
            date.fromisoformat(args.cutoff),
            date.fromisoformat(args.previous_cutoff) if args.previous_cutoff else None,
        )
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
