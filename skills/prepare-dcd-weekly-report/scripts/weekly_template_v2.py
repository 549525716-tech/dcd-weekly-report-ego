#!/usr/bin/env python3
"""Pure V2 weekly calculations and read-only source/semantic matching.

Decimal values intentionally remain Decimal until the caller formats the final
cells (or serializes with default=str). Nothing here writes files or live data.
"""
from __future__ import annotations

from calendar import monthrange
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path


VEHICLE_HEADERS = ["月末车源增长目标", "本周完成", "完成率", "GAP", "上周车源", "本周车源增长", "上月末车源"]
COMMERCIAL_HEADERS = ["基础消耗目标", "达成消耗", "完成率", "日均消耗", "消耗缺口", "还需日达成消耗", "{day}日消耗", "还需日增长消耗"]


def number(value, label="value"):
    """Missing stays None; malformed, boolean and nonfinite values fail."""
    if value is None or (isinstance(value, str) and value.strip().lower() in {"", "null"}):
        return None
    if isinstance(value, bool):
        raise ValueError(f"{label}: boolean is not an amount")
    try:
        result = Decimal(str(value).replace(",", "").strip())
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{label}: invalid number") from exc
    if not result.is_finite():
        raise ValueError(f"{label}: nonfinite number")
    return result


def _date(value):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value).strip()
    if len(text) == 8 and text.isdigit():
        return datetime.strptime(text, "%Y%m%d").date()
    return date.fromisoformat(text)


def _op(a, b, operation):
    return None if a is None or b is None else operation(a, b)


def _divide(a, b):
    return None if a is None or b in (None, 0) else a / b


def _stock(value, label):
    result = number(value, label)
    if result is not None and (result < 0 or result != result.to_integral_value()):
        raise ValueError(f"{label}: inventory must be a nonnegative integer")
    return result


def calculate_vehicle(previous, current, month_end, target):
    """Target is month-end total inventory despite the template's growth label."""
    p, c, m = (_stock(v, n) for v, n in [(previous, "previous"), (current, "current"), (month_end, "month_end")])
    t = number(target, "target")
    values = [t, c, _divide(c, t), _op(t, c, lambda a, b: a - b), p, _op(c, p, lambda a, b: a - b), m]
    return {"headers": VEHICLE_HEADERS[:], "values": values, "target_action": "keep", "unresolved": [VEHICLE_HEADERS[i] for i, v in enumerate(values) if v is None], "evidence_status": "calculation_only"}


def calculate_commercial(cutoff, base, promotion, growth_basis="monthly_daily_average", total_actual=None, period_override_ref=None, total_target=None, source_scope_override=None, canonical_reporting_policy=None, raw_c2_source=None):
    """Rows accept target/actual/daily/weekly and optional scope/cutoff.

    Actual is MTD through cutoff. total_target is an independently read user
    target, not inferred from component targets. A conflicting target is flagged
    without changing it or invalidating independent actual/day/week amounts.
    Weekly is a separately established weekly
    amount, never inferred from two cross-month MTD values. All H cells subtract
    this row's monthly daily average. Targets are returned but never writable.
    An explicit source_scope_override can authorize a same-owner/date composite
    display using core promotion revenue. By default it preserves the separate
    C2 monthly metric; it never authorizes numeric writes into formula cells.
    A separately authorized canonical_reporting_policy may unify report consumers
    while preserving the raw C2 source solely for reconciliation.
    """
    day = _date(cutoff)
    if day.weekday() != 4 and not (isinstance(period_override_ref, str) and period_override_ref.strip()):
        raise ValueError("non-Friday cutoff requires period_override_ref")
    if growth_basis != "monthly_daily_average":
        raise ValueError("only monthly_daily_average is authorized")
    if not isinstance(base, dict) or not isinstance(promotion, dict):
        raise ValueError("base and promotion must be input dictionaries")
    composite = source_scope_override is not None
    canonical = canonical_reporting_policy == "base_plus_aeolus_all_consumers"
    if canonical_reporting_policy is not None and (not canonical or not composite):
        raise ValueError("canonical reporting policy requires its explicit scoped composite override")
    if composite:
        expected_keys = {"owner", "cutoff", "authorization_ref", "promotion_source_kind", "total_rule", "c2_revenue_policy"}
        override = source_scope_override
        if not isinstance(override, dict) or set(override) != expected_keys or not all(isinstance(v, str) and v.strip() for v in override.values()):
            raise ValueError("source_scope_override requires exact owner/cutoff/authorization and metric policies")
        if (override["cutoff"] != day.isoformat() or override["promotion_source_kind"] != "aeolus_core"
                or override["total_rule"] != "base_plus_promotion"
                or override["c2_revenue_policy"] != ("raw_source_preserved_reporting_total_unified" if canonical else "separate_source_unchanged")
                or base.get("source_kind") != "c2_base_consumption" or promotion.get("source_kind") != "aeolus_core"
                or any(row.get("scope") != override["owner"] or row.get("cutoff") != override["cutoff"] for row in (base, promotion))):
            raise ValueError("source_scope_override does not match the authorized sources, owner or cutoff")
        if total_actual is not None:
            destination = "raw_c2_source evidence" if canonical else "its separate table"
            raise ValueError(f"authorized composite total must be base plus promotion; keep C2 revenue in {destination}")
        if promotion.get("weekly") is not None and (promotion.get("weekly_source_kind") != "aeolus_core" or not isinstance(promotion.get("weekly_evidence_ref"), str) or not promotion["weekly_evidence_ref"].strip()):
            raise ValueError("composite promotion weekly actual needs separate same-basis Aeolus evidence; do not reuse C2 weekly delta")
    for name, row in [("base", base), ("promotion", promotion)]:
        is_revenue = row.get("source_kind") in {"aeolus_core", "aeolus_independent_paid"} or row.get("metric_basis") == "revenue_not_c2_consumption"
        if is_revenue and not (composite and name == "promotion" and row.get("source_kind") == "aeolus_core"):
            raise ValueError(f"{name}: promotion revenue cannot be mixed into C2 consumption components")
        if row.get("cutoff") is not None and _date(row["cutoff"]) != day:
            raise ValueError(f"{name}: mismatched cutoff")
    if (base.get("scope") is not None or promotion.get("scope") is not None) and base.get("scope") != promotion.get("scope"):
        raise ValueError("base and promotion scopes differ or one is missing")
    parsed = [{k: number(row.get(k), f"{name}.{k}") for k in ("target", "actual", "daily", "weekly")} for name, row in [("base", base), ("promotion", promotion)]]
    total = {k: _op(parsed[0][k], parsed[1][k], lambda a, b: a + b) for k in ("actual", "daily", "weekly")}
    # Even a displayed total target is user-owned, not an inferred sum to paste.
    total["target"] = number(total_target, "total_target")
    conflicts = []
    component_targets = _op(parsed[0]["target"], parsed[1]["target"], lambda a, b: a + b)
    if total["target"] is not None and component_targets is not None and total["target"] != component_targets:
        conflicts.append({"field": "total_target", "reason": "user_total_differs_from_component_targets", "user_total": total["target"], "component_sum": component_targets, "action": "preserve_and_review"})
    independent = number(total_actual, "total_actual")
    residual = _op(independent, total["actual"], lambda a, b: a - b)
    if independent is not None and total["actual"] is None:
        raise ValueError("independent total cannot replace missing component actuals")
    if residual is not None and abs(residual) > Decimal("0.01"):
        raise ValueError("independent total does not reconcile to components within 0.01")
    remaining = monthrange(day.year, day.month)[1] - day.day
    results = []
    for name, source in zip(("base", "promotion", "total"), [*parsed, total]):
        t, a = source["target"], source["actual"]
        average = _divide(a, Decimal(day.day))
        gap = _op(t, a, lambda x, y: x - y)
        required = _divide(gap, Decimal(remaining))
        growth = _op(required, average, lambda x, y: x - y)
        headers = COMMERCIAL_HEADERS[:]
        headers[0] = {"base": "基础消耗目标", "promotion": "推广目标", "total": "共计"}[name]
        headers[6] = f"{day.day}日消耗" if name == "base" else "本周完成"
        values = [t, a, _divide(a, t), average, gap, required, source["daily"] if name == "base" else source["weekly"], growth]
        results.append({"name": name, "headers": headers, "values": values, "target_action": "keep", "unresolved": [headers[i] for i, v in enumerate(values) if v is None]})
    output = {"cutoff": day.isoformat(), "elapsed_days": day.day, "remaining_days": remaining, "growth_basis": growth_basis, "rows": results, "conflicts": conflicts, "total_reconciliation_residual": residual, "evidence_status": "calculation_only", "period_override_ref": period_override_ref, "source_scope_override": dict(source_scope_override) if composite else None, "metric_basis": "user_authorized_composite_display_not_c2_revenue" if composite else "same_basis_consumption"}
    if canonical:
        from commercial_reporting import build_reporting_contract
        output["commercial_reporting"] = build_reporting_contract(
            cutoff=day.isoformat(), owner=override["owner"], authorization_ref=override["authorization_ref"],
            base=base, promotion=promotion, raw_c2_source=raw_c2_source,
            month_target=total["target"], weekly_actual=total["weekly"])
        output["metric_basis"] = canonical_reporting_policy
    elif raw_c2_source is not None:
        raise ValueError("raw_c2_source reconciliation requires an explicit canonical reporting policy")
    if composite and not canonical:
        output["publication_requirements"] = {"distinct_visible_basis_labels": True, "unlabeled_dual_totals_allowed": False}
    return output


def _id(value):
    if value is None or isinstance(value, bool):
        raise ValueError("missing or invalid merchant_id")
    text = str(value).strip()
    if text.endswith(".0") and text[:-2].isdigit():
        text = text[:-2]
    if not text or text.lower() in {"null", "nan", "none"}:
        raise ValueError("missing or invalid merchant_id")
    return text


def _index(records, label):
    result = {}
    for row in records:
        mid = _id(row.get("merchant_id"))
        if mid in result:
            raise ValueError(f"{label}: duplicate merchant_id {mid}")
        result[mid] = dict(row, merchant_id=mid)
    return result


def annual_unrecovered(baseline, current, owner, cutoff, baseline_date):
    """Endpoint comparison only, not a claim about every day during the year."""
    end, start = _date(cutoff), _date(baseline_date)
    if start != date(end.year - 1, 12, 31):
        raise ValueError("baseline_date must be previous year December 31")
    if not isinstance(owner, str) or not owner.strip():
        raise ValueError("owner is required")
    owner = owner.strip()
    before, after = _index(baseline, "baseline"), _index(current, "current")
    result = {"baseline_date": start.isoformat(), "cutoff": end.isoformat(), "owner": owner, "unrecovered": [], "excluded": [], "unresolved": [], "meaning": "baseline positive and current zero; not proof of never recovered during year", "evidence_status": "calculation_only"}
    for mid, old in before.items():
        if str(old.get("owner") or "").strip() != owner:
            continue
        if old.get("snapshot_date") is not None and _date(old["snapshot_date"]) != start:
            raise ValueError("baseline record date mismatch")
        prior = _stock(old.get("inventory"), f"baseline.{mid}.inventory")
        if prior is None:
            result["unresolved"].append({"merchant_id": mid, "reason": "baseline_inventory_missing"})
            continue
        if prior == 0:
            continue
        latest = after.get(mid)
        if latest is None:
            result["unresolved"].append({"merchant_id": mid, "reason": "current_record_missing"})
            continue
        if latest.get("snapshot_date") is not None and _date(latest["snapshot_date"]) != end:
            raise ValueError("current record date mismatch")
        current_owner = str(latest.get("owner") or "").strip()
        if not current_owner:
            result["unresolved"].append({"merchant_id": mid, "reason": "current_owner_missing"})
            continue
        if current_owner != owner:
            result["excluded"].append({"merchant_id": mid, "reason": "owner_transferred", "current_owner": current_owner})
            continue
        inventory = _stock(latest.get("inventory"), f"current.{mid}.inventory")
        if inventory is None:
            result["unresolved"].append({"merchant_id": mid, "reason": "current_inventory_missing"})
        elif inventory == 0:
            full_name = latest.get("full_name") or old.get("full_name")
            short_name = latest.get("name") or old.get("name")
            old_price, new_price = number(old.get("avg_price"), "baseline.avg_price"), number(latest.get("avg_price"), "current.avg_price")
            result["unrecovered"].append({"merchant_id": mid, "name": short_name, "full_name": full_name, "owner": owner, "baseline_inventory": prior, "current_inventory": inventory, "baseline_avg_price": old_price, "current_avg_price": new_price, "values": [mid, full_name, short_name, owner, prior, inventory, inventory - prior, old_price, new_price]})
    return result


def extract_snapshot(path, owner=None, sheet_name=None):
    """Read-only inventory extraction; callers must validate source date/scope.

    New-format monthly inventory is cumulative and is never a daily snapshot.
    Legacy 商户本月累计 has a snapshot 在售车源数 field and row-level dates.
    Keep all owners for annual matching to distinguish transfers from absence.
    """
    from openpyxl import load_workbook
    book = load_workbook(Path(path), read_only=True, data_only=True)
    try:
        selected = sheet_name or next((s for s in ("商户当日数据", "商户本月累计") if s in book.sheetnames), None)
        if selected not in {"商户当日数据", "商户本月累计"} or selected not in book.sheetnames:
            raise ValueError("no verified snapshot sheet; monthly cumulative inventory is not a snapshot")
        sheet = book[selected]
        rows = sheet.iter_rows(values_only=True)
        headers = [str(x or "").strip() for x in next(rows, [])]
        normalized = ["".join(x.lower().split()) for x in headers]
        aliases = {"merchant_id": ("商户id", "商家id"), "owner": ("c2负责人",), "inventory": ("在售车源数", "dcd在售车源量"), "name": ("商户简称", "商家简称"), "full_name": ("商户全称", "商家全称"), "avg_price": ("在售车均价", "在售车源均价"), "snapshot_date": ("统计日期",)}
        indices = {}
        for key, names in aliases.items():
            matches = [i for i, h in enumerate(normalized) if h in names]
            if len(matches) > 1 or (not matches and key in {"merchant_id", "owner", "inventory"}):
                raise ValueError(f"missing or ambiguous {key} header")
            indices[key] = matches[0] if matches else None
        if selected == "商户本月累计" and (headers[indices["inventory"]] != "在售车源数" or indices["snapshot_date"] is None):
            raise ValueError("legacy snapshot needs 在售车源数 and 统计日期")
        records = []
        for row_number, row in enumerate(rows, 2):
            if not any(v is not None for v in row):
                continue
            record = {key: row[ix] if ix is not None and ix < len(row) else None for key, ix in indices.items()}
            if owner is not None and str(record["owner"] or "").strip() != owner:
                continue
            record["merchant_id"] = _id(record["merchant_id"])
            record["inventory"] = _stock(record["inventory"], f"row {row_number}")
            record["avg_price"] = number(record["avg_price"], f"row {row_number}.avg_price")
            if record["snapshot_date"] is not None:
                record["snapshot_date"] = _date(record["snapshot_date"]).isoformat()
            record["source_row"] = row_number
            records.append(record)
        _index(records, "snapshot")
        return {"path": str(Path(path).resolve()), "sheet": selected, "records": records, "source_dates": sorted({r["snapshot_date"] for r in records if r["snapshot_date"]}), "date_verified": False, "owner_filter": owner, "evidence_status": "read_only_extraction"}
    finally:
        book.close()


def resolve_semantic_target(candidates, report_period_key, section_path, anchor, headers=None, kind="table"):
    """Candidates are observed records, not fabricated expected positions.

    Each needs report_period_key, section_path, anchor, template_version = 2,
    target_id and is_historical=False. Tables require complete nonempty headers.
    Prose requires headers=None and an explicitly kind='prose' candidate.
    Legacy candidates without kind remain tables. No fuzzy/old-position fallback.
    """
    if not report_period_key or not section_path or not anchor:
        raise ValueError("complete semantic target identity is required")
    if kind not in {"table", "prose"}:
        raise ValueError("semantic target kind must be table or prose")
    if kind == "table" and not headers:
        raise ValueError("table targets require complete nonempty headers")
    if kind == "prose" and headers is not None:
        raise ValueError("prose targets require headers=None")
    matches = [c for c in candidates if c.get("report_period_key") == report_period_key and c.get("section_path") == section_path and c.get("anchor") == anchor and c.get("headers") == headers and c.get("kind", "table") == kind and c.get("template_version") == 2 and c.get("is_historical") is False]
    if len(matches) != 1 or not matches[0].get("target_id"):
        raise ValueError("semantic target is missing, duplicated, historical, or not V2")
    return dict(matches[0])
