#!/usr/bin/env python3
"""Source/period/plan gates shared by dispatch, frozen writes and final QA.

Pure validation is not live evidence. Callers must capture the cited sources and
actual saved readbacks; no browser, global memory or historical output is edited.
"""
from __future__ import annotations

import copy
import csv
import io
import json
import re
from datetime import date, datetime, timedelta
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

from weekly_template_v2 import number, _id
from aeolus_date_evidence import validate_date_evidence

POLICIES = {"preserve_no_write", "required_source_backed"}
DAILY_METRICS = {"current_mean", "attainment", "gap", "previous_mean", "week_growth", "previous_month_mean"}
ACTION_TYPES = {"new_sign", "recovery", "existing_stock_growth"}


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} is required")
    return value


def _day(value):
    parsed = date.fromisoformat(value)
    if parsed.isoformat() != value:
        raise ValueError("dates must use exact YYYY-MM-DD")
    return parsed


def _numeric(value, label):
    result = number(value, label)
    if result is None:
        raise ValueError(f"{label}: missing is not zero")
    return result


def _source(source, owner, start, end, kind):
    if not isinstance(source, dict) or source.get("owner") != owner or source.get("kind") != kind:
        raise ValueError(f"{kind}: source owner/kind mismatch")
    if source.get("window_start") != start or source.get("window_end") != end:
        raise ValueError(f"{kind}: exact source window mismatch; rolling/current-month tiles are not historical evidence")
    for key in ("evidence_ref", "url", "panel", "metric"):
        _text(source.get(key), f"source.{key}")
    if kind == "aeolus_independent_paid":
        # A source-kind label cannot relabel a core promotion tile. Unknown
        # field semantics stop for review rather than borrowing a core value.
        metric = source["metric"].strip()
        if (source["panel"].strip() != "独立付费管理"
                or ("独立付费" not in metric and metric != "independent_paid")
                or any(term in metric.lower() for term in ("总推广", "营销包", "推广包", "c2", "核心指标"))):
            raise ValueError("independent paid source must be 独立付费管理 and an independent-paid metric; core/total promotion/C2 cannot substitute")
        validate_date_evidence(source, owner=owner, start=start, end=end, cutoff=end)


def calculate_daily_vehicle(*, owner, cutoff, previous_cutoff, source, target):
    """Full daily series, not MTD cumulative inventory or a current rolling tile."""
    end, previous = _day(cutoff), _day(previous_cutoff)
    if previous >= end:
        raise ValueError("previous cutoff must precede current cutoff")
    month_start = end.replace(day=1)
    previous_month_end = month_start - timedelta(days=1)
    previous_month_start = previous_month_end.replace(day=1)
    previous_start = previous.replace(day=1)
    first = min(previous_start, previous_month_start)
    _source(source, owner, first.isoformat(), cutoff, "daily_vehicle_series")
    if source.get("metric_basis") != "daily_snapshot_total":
        raise ValueError("daily vehicle requires daily_snapshot_total, never monthly cumulative or rolling average")
    rows = source.get("rows")
    if not isinstance(rows, list) or not rows:
        raise ValueError("complete daily vehicle series is required")
    by_date = {}
    for row in rows:
        day = _day(row["date"])
        value = _numeric(row.get("value"), "daily inventory")
        if day in by_date or day < first or day > end or value < 0 or value != value.to_integral_value():
            raise ValueError("daily vehicle has duplicate/out-of-window date or invalid inventory")
        by_date[day] = value
    expected = {first + timedelta(days=i) for i in range((end - first).days + 1)}
    if set(by_date) != expected:
        raise ValueError("daily vehicle dates missing: " + ",".join(d.isoformat() for d in sorted(expected - set(by_date))))
    def average(start, stop):
        days = [start + timedelta(days=i) for i in range((stop - start).days + 1)]
        return sum(by_date[d] for d in days) / Decimal(len(days))
    current_mean, previous_mean = average(month_start, end), average(previous_start, previous)
    t = _numeric(target, "observed daily vehicle monthly target")
    if t <= 0:
        raise ValueError("daily vehicle target must be positive for the required attainment slot")
    metrics = {"current_mean": current_mean, "previous_mean": previous_mean,
        "previous_month_mean": average(previous_month_start, previous_month_end),
        "week_growth": current_mean - previous_mean, "gap": t - current_mean, "attainment": current_mean / t}
    return {"metrics": {k: str(v) for k, v in metrics.items()}, "target": str(t), "target_action": "keep",
        "windows": {"current": [month_start.isoformat(), cutoff], "previous": [previous_start.isoformat(), previous_cutoff],
                    "previous_month": [previous_month_start.isoformat(), previous_month_end.isoformat()]},
        "source_ref": source["evidence_ref"], "evidence_status": "calculation_only"}


def build_action_plan(*, owner, cutoff, candidates, exclusions, quantity_overrides=None,
                      aggregate_new_sign_goals=None):
    """Resolve merchant rows and separately sourced, unassigned new-sign goals.

    Aggregate goals require goal_id (aggregate-new-sign:<stable-key>), owner,
    cutoff, action=new_sign, count, quantity and a unique field-level source_ref.
    They never create merchant entries or promotion amounts. merchant_count
    continues to count only identified merchants, not unassigned goal counts.
    """
    _day(cutoff)
    _text(owner, "owner")
    if not isinstance(candidates, list) or not isinstance(exclusions, list):
        raise ValueError("action candidates and explicit exclusions must be lists")
    removed = {}
    for row in exclusions:
        mid = _id(row.get("merchant_id"))
        if mid in removed or row.get("owner") != owner or row.get("cutoff") != cutoff:
            raise ValueError("exclusion ID/owner/cutoff mismatch")
        _text(row.get("authorization_ref"), "exclusion.authorization_ref")
        removed[mid] = copy.deepcopy(row)
    overrides = {}
    for row in quantity_overrides or []:
        mid = _id(row.get("merchant_id"))
        if mid in overrides or row.get("owner") != owner or row.get("cutoff") != cutoff:
            raise ValueError("quantity override ID/owner/cutoff mismatch")
        _text(row.get("authorization_ref"), "quantity_override.authorization_ref")
        overrides[mid] = row
    entries, seen = [], set()
    for raw in candidates:
        row = copy.deepcopy(raw)
        mid = _id(row.get("merchant_id"))
        if mid in seen:
            raise ValueError("action plan duplicate merchant ID; reconcile conflicting sources before freezing")
        seen.add(mid)
        if row.get("owner") != owner or row.get("cutoff") != cutoff:
            raise ValueError("action candidate owner/cutoff mismatch")
        _text(row.get("source_ref"), "candidate.source_ref")
        if mid in removed:
            continue
        if mid in overrides:
            row["quantity"] = overrides[mid]["quantity"]
            row["quantity_basis"] = "current_user_override"
            row["quantity_source_ref"] = overrides[mid]["authorization_ref"]
        if row.get("action") not in ACTION_TYPES:
            raise ValueError("action must be new_sign, recovery or existing_stock_growth")
        quantity = _numeric(row.get("quantity"), "planned quantity")
        if quantity < 0 or quantity != quantity.to_integral_value():
            raise ValueError("planned quantity must be a nonnegative integer")
        row.update(merchant_id=mid, quantity=int(quantity))
        if row.get("promotion_amount") is not None:
            amount = _numeric(row["promotion_amount"], "planned promotion amount")
            if amount < 0:
                raise ValueError("planned amount cannot be negative")
            row["promotion_amount"] = str(amount)
        entries.append(row)
    if set(overrides) - seen:
        raise ValueError("quantity override refers to an unknown merchant; never create a source row")
    if aggregate_new_sign_goals is not None and not isinstance(aggregate_new_sign_goals, list):
        raise ValueError("aggregate_new_sign_goals must be a list")
    aggregate_goals, goal_ids, goal_sources = [], set(), set()
    goal_fields = {"goal_id", "owner", "cutoff", "action", "count", "quantity", "source_ref"}
    for raw in aggregate_new_sign_goals or []:
        if not isinstance(raw, dict) or set(raw) != goal_fields:
            raise ValueError("aggregate new-sign goal requires only goal_id/owner/cutoff/action/count/quantity/source_ref; merchant IDs and amounts are forbidden")
        row = copy.deepcopy(raw)
        goal_id = _text(row["goal_id"], "aggregate goal_id")
        if not re.fullmatch(r"aggregate-new-sign:[A-Za-z0-9][A-Za-z0-9._:-]*", goal_id):
            raise ValueError("aggregate goal_id must use aggregate-new-sign:<stable-key>, never a merchant ID")
        source_ref = _text(row["source_ref"], "aggregate source_ref").strip()
        if goal_id in goal_ids or goal_id in seen or source_ref in goal_sources:
            raise ValueError("duplicate aggregate goal ID/source or collision with merchant ID")
        if row["owner"] != owner or row["cutoff"] != cutoff or row["action"] != "new_sign":
            raise ValueError("aggregate goal owner/cutoff mismatch; only unassigned new_sign is allowed")
        count = _numeric(row["count"], "aggregate planned count")
        quantity = _numeric(row["quantity"], "aggregate planned quantity")
        if count <= 0 or count != count.to_integral_value():
            raise ValueError("aggregate planned count must be a positive integer")
        if quantity < 0 or quantity != quantity.to_integral_value():
            raise ValueError("aggregate planned quantity must be a nonnegative integer")
        row.update(count=int(count), quantity=int(quantity), source_ref=source_ref)
        aggregate_goals.append(row)
        goal_ids.add(goal_id)
        goal_sources.add(source_ref)
    totals = {action: sum(row["quantity"] for row in entries if row["action"] == action) for action in sorted(ACTION_TYPES)}
    totals["new_sign"] += sum(row["quantity"] for row in aggregate_goals)
    totals["total"] = sum(totals.values())
    totals["promotion_total"] = str(sum((_numeric(row["promotion_amount"], "promotion") for row in entries if row.get("promotion_amount") is not None), Decimal(0)))
    totals["merchant_count"] = len(entries)
    result = {"schema": "weekly-action-plan.v1", "owner": owner, "cutoff": cutoff,
        "candidates": copy.deepcopy(candidates), "exclusions": copy.deepcopy(exclusions),
        "quantity_overrides": copy.deepcopy(quantity_overrides or []), "entries": entries, "totals": totals,
        "evidence_status": "resolved_plan_not_actual_or_commitment"}
    if aggregate_goals:
        result["aggregate_new_sign_goals"] = aggregate_goals
    return result


def validate_action_plan(plan):
    if not isinstance(plan, dict) or plan.get("schema") != "weekly-action-plan.v1":
        raise ValueError("one canonical weekly-action-plan.v1 is required")
    rebuilt = build_action_plan(**{k: plan.get(k) for k in ("owner", "cutoff", "candidates", "exclusions", "quantity_overrides", "aggregate_new_sign_goals")})
    if rebuilt != plan:
        raise ValueError("action plan entries/totals differ from merchant-ID candidates, current exclusions/overrides and sourced aggregate goals")
    return rebuilt


def validate_tag_archive(archive):
    """Archive unknown native metadata honestly; unknown blocks reuse, not capture."""
    if not isinstance(archive, dict) or archive.get("schema") != "merchant-tag-archive.v1" or not isinstance(archive.get("records"), list):
        raise ValueError("merchant-tag-archive.v1 records are required")
    seen = set()
    for row in archive["records"]:
        for key in ("owner", "list_type", "source_period", "captured_at"):
            _text(row.get(key), key)
        timestamp = datetime.fromisoformat(row["captured_at"])
        if timestamp.tzinfo is None:
            raise ValueError("tag captured_at requires timezone")
        key = (row["owner"], _id(row.get("merchant_id")), row["list_type"], row["source_period"], row["captured_at"])
        if key in seen:
            raise ValueError("duplicate merchant tag snapshot")
        seen.add(key)
        source = row.get("source", {})
        for name in ("url", "sheet_id", "range", "evidence_ref"):
            _text(source.get(name), "tag.source." + name)
        fields = row.get("fields")
        if not isinstance(fields, dict) or not fields:
            raise ValueError("all observed tag fields, including blank values, must be archived")
        for name, field in fields.items():
            if not isinstance(field, dict) or "value" not in field or field.get("cell_type") not in {"native_dropdown", "unknown"}:
                raise ValueError("tag value must be explicit (including blank); type is native_dropdown or unknown")
            if field["value"] is not None and not isinstance(field["value"], (str, list)):
                raise ValueError("tag values must preserve native string/list/blank, never coerce yes/no to boolean")
            _text(field.get("cell_ref"), "tag cell_ref")
    return archive


def inherit_native_tags(archive, *, owner, merchant_id, list_type, target_fields, before):
    """No name join, generic default, boolean conversion or blank-value dropping."""
    validate_tag_archive(archive)
    boundary = datetime.fromisoformat(before)
    matching = [r for r in archive["records"] if r["owner"] == owner and _id(r["merchant_id"]) == _id(merchant_id)
        and r["list_type"] == list_type and datetime.fromisoformat(r["captured_at"]) <= boundary]
    if not matching:
        return {"status": "NO_ARCHIVED_LABEL", "fields": {}}
    latest_time = max(datetime.fromisoformat(r["captured_at"]) for r in matching)
    latest = [r for r in matching if datetime.fromisoformat(r["captured_at"]) == latest_time]
    if len(latest) != 1:
        raise ValueError("latest human labels conflict across source periods; reconcile before reuse")
    row, resolved = latest[0], {}
    for name, field in row["fields"].items():
        target = target_fields.get(name)
        if field["cell_type"] != "native_dropdown" or not isinstance(target, dict) or target.get("cell_type") != "native_dropdown":
            raise ValueError("native dropdown type unknown; archive retained, plain-text reuse forbidden")
        options = target.get("options")
        values = field["value"] if isinstance(field["value"], list) else [field["value"]]
        if not isinstance(options, list) or any(value not in (None, "") and value not in options for value in values):
            raise ValueError("latest human tag is not supported by observed target dropdown; never overwrite with a default")
        resolved[name] = {"value": copy.deepcopy(field["value"]), "cell_type": "native_dropdown",
            "target": copy.deepcopy(target), "source_ref": row["source"]["evidence_ref"], "action": "native_option_selection_only"}
    return {"status": "NATIVE_SELECTION_REQUIRED", "source_period": row["source_period"], "fields": resolved}


def validate_tag_manifest(document):
    archive = document.get("merchant_tag_archive")
    if archive is None and not document.get("native_dropdown_bindings"):
        return
    validate_tag_archive(archive)
    for binding in document.get("native_dropdown_bindings", []):
        _text(binding.get("task_key"), "native tag task_key")
        args = {key: binding.get(key) for key in ("owner", "merchant_id", "list_type", "target_fields", "before")}
        expected = inherit_native_tags(archive, **args)
        if binding.get("resolved") != expected:
            raise ValueError("native tag binding differs from latest archived owner/ID/list-type labels")


def _pointer(document, pointer):
    value = document
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise ValueError("slot payload_pointer must be absolute")
    for token in pointer[1:].split("/"):
        key = token.replace("~1", "/").replace("~0", "~")
        value = value[int(key)] if isinstance(value, list) else value[key]
    return value


def _cell_position(cell):
    match = re.fullmatch(r"([A-Z]+)([1-9][0-9]*)", str(cell))
    if not match:
        raise ValueError("target cell/range must be exact uppercase A1 notation")
    col = 0
    for char in match[1]:
        col = col * 26 + ord(char) - ord("A") + 1
    return int(match[2]), col


def _range_contains(target_range, cell):
    endpoints = str(target_range).split(":")
    if len(endpoints) not in (1, 2):
        raise ValueError("invalid target_range")
    start, end = _cell_position(endpoints[0]), _cell_position(endpoints[-1])
    point = _cell_position(cell)
    return start[0] <= point[0] <= end[0] and start[1] <= point[1] <= end[1]


def _source_bound_month_target(contract, intent, target):
    """Reuse the native write gate for one observed protected input, not formulas.

    This also covers tasks from another frozen manifest in the same batch.
    A transition declaration alone never waives the business protection.
    """
    if (target.get("is_formula") or not target.get("table_id")
            or intent.get("target_table_id") != target["table_id"]):
        return False
    try:
        document = json.loads(Path(intent.get("source_file")).read_text(encoding="utf-8"))
        pointer = intent.get("payload_pointer", "")
        payload = _pointer(document, pointer)
        if isinstance(payload, str) and "/" in pointer:
            payload = _pointer(document, pointer.rsplit("/", 1)[0])
    except (OSError, TypeError, KeyError, ValueError):
        return False
    if not isinstance(payload, dict) or "month_target_transition" not in payload:
        return False
    transition = payload["month_target_transition"]
    scope = intent.get("scope", {})
    if (not isinstance(transition, dict) or target["cell"] not in transition.get("cells", [])
            or document.get("owner") != contract.get("owner")
            or document.get("cutoff") != contract.get("cutoff")
            or transition.get("source_cutoff") != contract.get("previous_cutoff")
            or scope.get("url") != contract.get("report_url") or scope.get("week") != contract.get("period")):
        raise ValueError("month target migration must bind the current business owner/report/period/cutoffs")
    # Lazy import avoids module initialization cycles. This is the same gate
    # used by actual preflight/postcheck, not a second permission implementation.
    from check_write_intent import _check_native_formula_protection, _read_source_hash
    errors = []
    _read_source_hash(intent, errors)
    _check_native_formula_protection(intent, errors)
    if errors:
        raise ValueError("month target migration failed native gate: " + "; ".join(errors))
    guard = payload["native_formula_guard"]
    row, col = _cell_position(target["cell"])
    original = guard["source_cells"][row - 1][col - 1]["text"]
    if _numeric(original, "original month target") != _numeric(target["value"], "protected original month target"):
        raise ValueError("month target migration original value differs from protected snapshot")
    monthly = document["month_target_source"]["targets"]
    if ("daily_vehicle" in contract.get("required_fields", []) and "vehicle_daily_average" in monthly
            and _numeric(contract["daily_vehicle"]["target"], "daily target") != _numeric(monthly["vehicle_daily_average"], "new month daily target")):
        raise ValueError("daily vehicle calculations must use the source-backed new month target")
    return True


def guard_protected_targets(contract, intents):
    """Check all actual writes, including undeclared slots and other manifests.

    A different anchor/task name is not a different table. Distinct observed
    native table IDs may disambiguate equal A1 addresses; absent IDs fail closed.
    """
    for intent in intents:
        if intent.get("recipe_id") != "sheet_values_v1":
            continue
        scope = intent.get("scope", {})
        actual_table = intent.get("target_table_id")
        if actual_table is not None:
            _text(actual_table, "target_table_id")
            _text(intent.get("table_identity_ref"), "table_identity_ref")
            if intent.get("phase") in {"preflight", "postcheck"}:
                if intent.get("observed_target_table_id") != actual_table:
                    raise ValueError("actual observed native table ID differs from frozen target_table_id")
                _text(intent.get("observed_table_identity_ref"), "observed_table_identity_ref")
        formula_targets = [{"scope": slot["scope"], "cell": slot["cell"], "table_id": slot.get("table_id"), "is_formula": True}
            for slot in contract.get("slots", []) if slot.get("action") == "formula_readback"]
        for target in [*contract.get("protected_targets", []), *formula_targets]:
            protected_scope = target["scope"]
            if any(scope.get(k) != protected_scope.get(k) for k in ("url", "week")):
                continue
            protected_table = target.get("table_id")
            if protected_table and actual_table and protected_table != actual_table:
                continue
            if _range_contains(intent.get("target_range"), target["cell"]):
                if _source_bound_month_target(contract, intent, target):
                    continue
                label = "native formula" if target.get("is_formula") else "monthly target"
                raise ValueError(f"actual write intersects a protected {label}; unlisted slots/anchor aliases do not waive protection")


def _binding_scale(metric, binding):
    scale = _numeric(binding.get("scale", 1), "display scale")
    if "format" in binding:
        if (binding["format"] != "percent" or metric not in {"independent_paid.ratio", "daily_vehicle.attainment"}
                or scale != 1 or "cell" not in binding or "whole_text" in binding
                or type(binding.get("precision")) is not int or not 2 <= binding["precision"] <= 8):
            raise ValueError("explicit percent binding requires a ratio matrix cell, fraction precision 2..8 and scale=1")
    allowed = {Decimal(1), Decimal(100)} if metric == "daily_vehicle.attainment" else {Decimal(1)}
    if scale not in allowed:
        raise ValueError("display scale must be 1; only daily_vehicle.attainment permits percent scale 100")
    return scale


def _validate_formula_slot(slot, contract):
    cells = contract.get("daily_vehicle", {}).get("cells", {})
    required = {"target", "current_mean", "previous_mean", "previous_month_mean", "attainment", "gap", "week_growth"}
    if set(cells) != required or len(set(cells.values())) != len(cells):
        raise ValueError("daily formula readback requires the complete unique observed target/input/formula cells")
    for cell in cells.values():
        _cell_position(cell)
    expressions = {"attainment": f"={cells['current_mean']}/{cells['target']}",
        "gap": f"={cells['target']}-{cells['current_mean']}",
        "week_growth": f"={cells['current_mean']}-{cells['previous_mean']}"}
    metric = slot["metric"].removeprefix("daily_vehicle.")
    if (not slot["metric"].startswith("daily_vehicle.") or metric not in expressions
            or slot.get("cell") != cells[metric] or slot.get("original_formula") != expressions[metric]):
        raise ValueError("formula readback must preserve the observed native daily formula and semantic cell references")
    _text(slot.get("formula_source_ref"), "original native formula evidence")
    triggers = slot.get("trigger_task_keys")
    input_metrics = {"daily_vehicle." + k for k in ("current_mean", "previous_mean", "previous_month_mean")}
    input_slots = [s for s in contract["slots"] if s.get("metric") in input_metrics]
    expected = {s["task_key"] for s in input_slots}
    if (not isinstance(triggers, list) or len(triggers) != len(set(triggers)) or set(triggers) != expected
            or slot.get("task_key") not in expected or len(input_slots) != 3):
        raise ValueError("formula readback must bind all three actual source-input tasks and its final observation task")
    for source_slot in input_slots:
        metric_name = source_slot["metric"].split(".", 1)[1]
        if (source_slot.get("action") != "write" or source_slot.get("target_range") != cells[metric_name]
                or source_slot.get("binding", {}).get("cell") != [0, 0]):
            raise ValueError("formula-driven daily inputs must use exact single input cells, never whole-row numerical overwrite")


def validate_business_contract(contract):
    if not isinstance(contract, dict) or contract.get("schema") != "weekly-business-contract.v1":
        raise ValueError("weekly-business-contract.v1 is required")
    for key in ("owner", "report_url", "period", "authorization_ref"):
        _text(contract.get(key), key)
    cutoff, previous = _day(contract["cutoff"]), _day(contract["previous_cutoff"])
    if previous >= cutoff or contract.get("period_key") != f"{cutoff:%Y-%m}-W{(cutoff.day - 1) // 7 + 1}":
        raise ValueError("business period/cutoff/previous cutoff mismatch")
    mode = contract.get("mode")
    if mode not in {"full_week", "amendment", "sheet_update", "existing_draft"}:
        raise ValueError("business contract requires its current run mode")
    required = contract.get("required_fields")
    if not isinstance(required, list) or len(required) != len(set(required)) or not required:
        raise ValueError("explicit current required_fields are required")
    policies = contract.get("policies", {})
    if any(v not in POLICIES for v in policies.values()):
        raise ValueError("unknown source-backed policy")
    if mode in {"full_week", "existing_draft"}:
        if not {k for k, v in policies.items() if v == "required_source_backed"} <= set(required):
            raise ValueError("full report cannot skip a source-backed required area using old deferred rules")
    if set(required) - {"daily_vehicle", "independent_paid", "action_plan"}:
        raise ValueError("unknown required business field")
    metrics = {}
    if "daily_vehicle" in required:
        inputs = contract.get("daily_vehicle", {})
        result = calculate_daily_vehicle(owner=contract["owner"], cutoff=contract["cutoff"], previous_cutoff=contract["previous_cutoff"],
            source=inputs.get("source"), target=inputs.get("target"))
        metrics.update({"daily_vehicle." + k: v for k, v in result["metrics"].items()})
    if "independent_paid" in required:
        source = contract.get("independent_paid", {})
        _source(source, contract["owner"], cutoff.replace(day=1).isoformat(), cutoff.isoformat(), "aeolus_independent_paid")
        inventory = source.get("field_inventory")
        if not isinstance(inventory, list) or not inventory:
            raise ValueError("independent paid requires the complete observed target/dynamic field inventory")
        field_ids, dynamic_count = set(), 0
        for field in inventory:
            field_id = _text(field.get("field_id"), "independent field_id")
            _text(field.get("evidence_ref"), "independent field evidence_ref")
            if field_id in field_ids or field.get("kind") not in {"target", "dynamic"}:
                raise ValueError("independent field inventory duplicate/unknown kind")
            field_ids.add(field_id)
            if field["kind"] == "target":
                continue
            dynamic_count += 1
            metric = _text(field.get("metric"), "independent dynamic metric")
            if "independent_paid." + metric in metrics:
                raise ValueError("duplicate independent dynamic metric")
            metrics["independent_paid." + metric] = str(_numeric(field.get("value"), "independent dynamic source value"))
        if not dynamic_count:
            raise ValueError("independent paid cannot keep every field as a target")
    if "action_plan" in required:
        plan = validate_action_plan(contract.get("action_plan"))
        if plan["owner"] != contract["owner"] or plan["cutoff"] != contract["cutoff"]:
            raise ValueError("canonical action plan owner/cutoff mismatch")
        metrics.update({"action_plan." + k: str(v) for k, v in plan["totals"].items()})
    slots = contract.get("slots")
    if not isinstance(slots, list) or not slots:
        raise ValueError("required slots cannot be skipped")
    ids, covered = set(), set()
    protected = contract.get("protected_targets")
    if not isinstance(protected, list) or not protected:
        raise ValueError("observed protected_targets are required; targets are never write slots")
    for target in protected:
        _text(target.get("evidence_ref"), "protected target evidence_ref")
        _cell_position(target.get("cell"))
        if "value" not in target or not isinstance(target.get("scope"), dict):
            raise ValueError("protected target requires observed value and exact scope")
        if "table_id" in target:
            _text(target["table_id"], "protected target table_id")
    for slot in slots:
        key = _text(slot.get("slot_id"), "slot_id")
        if key in ids or slot.get("metric") not in metrics or slot.get("action") not in {"write", "formula_readback"}:
            raise ValueError("duplicate/unknown/kept slot: required current fields must actually refresh")
        ids.add(key)
        covered.add(slot["metric"])
        if (contract.get("daily_vehicle", {}).get("cells") and slot["metric"] in {
                "daily_vehicle.attainment", "daily_vehicle.gap", "daily_vehicle.week_growth"}
                and slot["action"] != "formula_readback"):
            raise ValueError("observed native daily formulas must remain formula_readback slots, never numerical write slots")
        if slot.get("scope", {}).get("week") != contract["period"]:
            raise ValueError("slot period differs from current business period")
        if not slot["metric"].startswith("action_plan.") and slot.get("scope", {}).get("url") != contract["report_url"]:
            raise ValueError("required report slot URL differs from the authorized report")
        for name in ("task_key", "recipe_id"):
            _text(slot.get(name), "slot." + name)
        if slot["action"] == "formula_readback":
            _validate_formula_slot(slot, contract)
        else:
            _text(slot.get("payload_pointer"), "slot.payload_pointer")
        if slot["recipe_id"] == "sheet_values_v1" and slot["action"] == "write":
            _text(slot.get("target_range"), "slot.target_range")
            if any(target["scope"] == slot["scope"] and _range_contains(slot["target_range"], target["cell"]) for target in protected):
                raise ValueError("required dynamic write intersects a protected monthly target")
        _binding_scale(slot["metric"], slot.get("binding", {}))
        binding = slot.get("binding", {})
        if binding.get("format") == "percent" and (slot["recipe_id"] != "sheet_values_v1" or slot["action"] != "write"):
            raise ValueError("explicit percent format is limited to a source-backed matrix write")
        if "whole_text" in binding and (binding.get("whole_text") is not True
                or set(binding) != {"whole_text", "precision", "scale"}
                or slot["recipe_id"] != "prose_inline_v1" or slot["action"] != "write"
                or _binding_scale(slot["metric"], binding) != 1):
            raise ValueError("whole_text requires a numeric native-cell prose write with only precision and scale=1")
    mandatory = set(metrics)
    if "action_plan" in required:
        mandatory -= {"action_plan.merchant_count", "action_plan.promotion_total"}
    if not mandatory <= covered:
        raise ValueError("required refreshed slots missing: " + ",".join(sorted(mandatory - covered)))
    return metrics


def validate_business_manifest(document, *, tasks=None, observations=None, intent=None):
    contract = document.get("weekly_business_contract")
    metrics = validate_business_contract(contract)
    if document.get("owner") != contract["owner"] or document.get("cutoff") != contract["cutoff"]:
        raise ValueError("business manifest owner/cutoff mismatch")
    by_task = {t["task_key"]: t for t in tasks} if tasks is not None else None
    guard_protected_targets(contract, ([intent] if intent is not None else list(by_task.values()) if by_task is not None else []))
    for slot in contract["slots"]:
        if intent is not None and intent.get("task_key") != slot["task_key"]:
            continue
        current = intent if intent is not None else by_task.get(slot["task_key"]) if by_task is not None else None
        if by_task is not None and current is None:
            raise ValueError("required slot has no actual batch task")
        if slot["action"] == "formula_readback":
            if current is not None and (current.get("scope") != slot["scope"] or current.get("recipe_id") != "sheet_values_v1"):
                raise ValueError("formula observation task must bind the same actual table scope")
            if by_task is not None:
                ordered = list(by_task)
                if any(key not in by_task for key in slot["trigger_task_keys"]) or slot["task_key"] != max(slot["trigger_task_keys"], key=ordered.index):
                    raise ValueError("formula readback must occur after the final source-input task")
            if observations is None:
                continue  # Original formula is frozen; no fabricated readback.
            observed = observations.get(slot["task_key"])
            if (not isinstance(observed, dict) or observed.get("observed_scope") != slot["scope"] or not observed.get("observed_result_ref")):
                raise ValueError("formula slot missing actual scoped readback after input refresh")
            cell = observed.get("observed_formula_cells", {}).get(slot["cell"], {})
            if cell.get("formula") != slot["original_formula"]:
                raise ValueError("native formula was overwritten or changed")
            precision = slot.get("binding", {}).get("precision")
            if type(precision) is not int or not 0 <= precision <= 8:
                raise ValueError("formula slot precision must be 0..8")
            expected = Decimal(metrics[slot["metric"]]) * _binding_scale(slot["metric"], slot.get("binding", {}))
            if _numeric(cell.get("value"), "formula displayed value") != expected.quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP):
                raise ValueError("formula readback differs from source-derived " + slot["metric"])
            continue
        if current is not None:
            for key in ("recipe_id", "scope", "payload_pointer", "target_range"):
                if current.get(key) != slot.get(key):
                    raise ValueError(f"business slot actual task {key} mismatch")
        payload = _pointer(document, slot["payload_pointer"])
        if not isinstance(payload, dict):
            raise ValueError("slot payload_pointer must identify its full payload object")
        if current is not None and current.get("recipe_id") == "prose_inline_v1" and current.get("expected_text") != payload.get("final_body"):
            raise ValueError("actual prose expected_text differs from frozen business final_body")
        observed = observations.get(slot["task_key"]) if observations is not None else None
        if observations is not None and (not isinstance(observed, dict) or observed.get("observed_scope") != slot["scope"] or not observed.get("observed_result_ref")):
            raise ValueError("required slot missing actual scoped readback")
        binding = slot.get("binding", {})
        if binding.get("whole_text") is True:
            cell = payload.get("native_table_cell")
            identity_keys = {"table_record", "cell_record", "cell_textblock_record", "zone_id", "row_index", "column_index"}
            if (not isinstance(cell, dict) or set(cell) != identity_keys | {"source_ref"}
                    or any(not isinstance(cell.get(k), str) or not cell[k].strip()
                           for k in ("table_record", "cell_record", "cell_textblock_record", "zone_id", "source_ref"))
                    or any(type(cell.get(k)) is not int or cell[k] < 0 for k in ("row_index", "column_index"))
                    or (current is not None and (current.get("native_table_cell") != cell
                                                or current.get("expected_zone_id") != cell["zone_id"]))):
                raise ValueError("whole_text is limited to the same frozen native_table_cell payload and actual task")
            if observed is not None:
                actual = observed.get("observed_native_table_cell")
                expected_identity = dict({k:cell[k] for k in identity_keys}, cell_count=1, textblock_count=1)
                if (actual != expected_identity or any(type(actual.get(k)) is not int
                        for k in ("row_index", "column_index", "cell_count", "textblock_count"))
                        or not observed.get("native_table_cell_result_ref")):
                    raise ValueError("whole_text readback requires actual same-cell native identity")
            value = observed.get("observed_text") if observed is not None else payload.get("final_body")
            if any(not isinstance(text, str) or not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?", text)
                   for text in (payload.get("final_body"), value)):
                raise ValueError("whole_text must be one complete plain Decimal numeric string, not prose or multiple numbers")
            value = Decimal(value)
            if value != Decimal(payload["final_body"]):
                raise ValueError("whole_text readback differs from its frozen numeric cell")
        elif "cell" in binding:
            matrix = observed.get("observed_raw_values", observed.get("observed_values")) if observed is not None else list(csv.reader(io.StringIO(payload["values_tsv"]), delimiter="\t"))
            row, col = binding["cell"]
            if type(row) is not int or type(col) is not int or row < 0 or col < 0:
                raise ValueError("slot cell must be a nonnegative zero-based position")
            value = matrix[row][col]
            if binding.get("format") == "percent":
                if current is not None:
                    specs = current.get("column_specs")
                    if (current.get("recipe_id") != "sheet_values_v1" or not isinstance(specs, list)
                            or col >= len(specs) or specs[col] != {"kind": "percent", "precision": binding["precision"] - 2}):
                        raise ValueError("percent binding requires matching percent column_specs display precision")
                values = [value]
                if observed is not None and "observed_raw_values" in observed:
                    values.append(observed.get("observed_values", [])[row][col])
                parsed = []
                for display in values:
                    if not isinstance(display, str) or not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?%", display):
                        raise ValueError("explicit percent display/raw values must carry %, never an ambiguous bare number")
                    parsed.append(_numeric(display[:-1], "percent slot") / 100)
                if len(set(parsed)) != 1:
                    raise ValueError("percent display/raw readbacks disagree in fraction units")
                value = parsed[0]
        else:
            text = observed.get("observed_text") if observed is not None else payload.get("final_body")
            prefix, suffix = binding.get("prefix"), binding.get("suffix")
            if not all(isinstance(v, str) and v for v in (text, prefix, suffix)):
                raise ValueError("slot prose needs unique exact prefix/suffix")
            matches = re.findall(re.escape(prefix) + r"\s*([+-]?\d[\d,]*(?:\.\d+)?)\s*" + re.escape(suffix), text)
            if len(matches) != 1:
                raise ValueError("slot value must occur exactly once")
            value = matches[0]
        precision = binding.get("precision")
        if type(precision) is not int or not 0 <= precision <= 8:
            raise ValueError("slot precision must be 0..8")
        expected = Decimal(metrics[slot["metric"]]) * _binding_scale(slot["metric"], binding)
        if _numeric(value, "observed slot") != expected.quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP):
            raise ValueError("required slot differs from source-derived " + slot["metric"])
    return {"status": "SOURCE_AND_SLOTS_CHECKED_NOT_LIVE_VERIFIED", "metrics": metrics}


def enforce_profile_refresh(profile, *, mode, identity, contracts, completed_parent_fields=()):
    """Only the exact configured recipient is affected; local amendments stay local."""
    template = profile.get("template", {})
    scope = template.get("source_backed_policy_scope", {})
    required = {field for field in ("daily_vehicle", "independent_paid")
                if template.get(field + "_policy") == "required_source_backed"}
    # Only the runner's hash-bound, completed-parent validator supplies this;
    # no plan/source field is accepted directly as inherited coverage.
    if (not isinstance(completed_parent_fields, (tuple, list, set, frozenset))
            or set(completed_parent_fields) - {"daily_vehicle", "independent_paid"}
            or (completed_parent_fields and mode != "existing_draft")):
        raise ValueError("completed parent coverage is restricted to existing-draft source-backed areas")
    covered = set(completed_parent_fields)
    for contract in contracts:
        validate_business_contract(contract)
        if (contract["owner"] != identity.get("owner") or contract["report_url"] != identity.get("report_url")
                or contract["cutoff"] != identity.get("target_cutoff", contract["cutoff"])
                or contract["period"] != identity.get("target_period", identity.get("period"))
                or ("source_cutoff" in identity and contract["previous_cutoff"] != identity["source_cutoff"])
                or contract["mode"] != mode):
            raise ValueError("business contract scope/period/mode differs from actual invocation")
        covered.update(contract["required_fields"])
    if scope.get("owner") != identity.get("owner") or scope.get("report_url") != identity.get("report_url"):
        return
    if mode in {"full_week", "existing_draft"} and not required <= covered:
        raise ValueError("profile requires fresh source-backed full-week fields: " + ",".join(sorted(required - covered)))
