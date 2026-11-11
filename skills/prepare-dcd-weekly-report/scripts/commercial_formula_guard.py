"""Pure guards for native commercial tables; no UI, file writes or formula synthesis."""
from __future__ import annotations

import copy
import json
import re
from calendar import monthrange
from datetime import date
from decimal import Decimal, InvalidOperation
from aeolus_date_evidence import validate_date_evidence


TARGET_METRICS = {"基础消耗目标": "base", "推广目标": "promotion", "共计": "total",
                  "本月推广目标": "promotion", "本月C2目标": "total",
                  "月末车源增长目标": "vehicle_month_end", "日均车源增长目标": "vehicle_daily_average"}
TARGET_HEADERS = set(TARGET_METRICS)
DERIVED_HEADERS = {"完成率", "日均消耗", "消耗缺口", "还需日达成消耗", "还需日增长消耗", "本月缺口", "达成率"}


def _address(row, col):
    letters = ""
    while col:
        col, rem = divmod(col - 1, 26)
        letters = chr(65 + rem) + letters
    return f"{letters}{row}"


def _bounds(a1):
    match = re.fullmatch(r"\$?([A-Z]{1,3})\$?([1-9]\d*)(?::\$?([A-Z]{1,3})\$?([1-9]\d*))?", str(a1).upper())
    if not match:
        raise ValueError("native guard requires a rectangular A1 range")
    def col(s):
        result = 0
        for char in s:
            result = result * 26 + ord(char) - 64
        return result
    c1, r1 = col(match[1]), int(match[2])
    c2, r2 = col(match[3] or match[1]), int(match[4] or match[2])
    if c2 < c1 or r2 < r1:
        raise ValueError("native guard range is reversed")
    return r1, c1, r2, c2


def _formula(value):
    try:
        result = json.loads(value) if isinstance(value, str) else copy.deepcopy(value)
    except (TypeError, json.JSONDecodeError) as exc:
        raise ValueError("invalid native formula JSON") from exc
    if not isinstance(result, dict) or result.get("v") != 1 or not isinstance(result.get("refs"), dict) or not isinstance(result.get("tree"), list) or not isinstance(result.get("tokens"), list):
        raise ValueError("missing native formula refs/tree/tokens")
    return result


def native_formula_inventory(source_cells):
    """Resolve table-local shared IDs from actual rich-copy cells, not cached values."""
    if not isinstance(source_cells, list) or not source_cells or not isinstance(source_cells[0], list) or not source_cells[0]:
        raise ValueError("native source_cells must be a nonempty rectangle from A1")
    width = len(source_cells[0])
    definitions, cells = {}, {}
    for r, row in enumerate(source_cells, 1):
        if not isinstance(row, list) or len(row) != width:
            raise ValueError("native source_cells must be rectangular")
        for c, cell in enumerate(row, 1):
            if not isinstance(cell, dict) or not isinstance(cell.get("attrs"), dict) or not isinstance(cell.get("text"), str):
                raise ValueError("native cell needs actual text and attrs")
            attrs = cell["attrs"]
            fid, raw = attrs.get("data-sheet-formula-id"), attrs.get("data-sheet-formula-data")
            if raw is not None:
                if not isinstance(fid, str) or not fid:
                    raise ValueError("native formula definition lacks its shared ID")
                parsed = _formula(raw)
                if fid in definitions and definitions[fid] != parsed:
                    raise ValueError("conflicting native shared formula definitions")
                definitions[fid] = parsed
            if fid is not None:
                if not isinstance(fid, str) or not fid:
                    raise ValueError("invalid native formula ID")
                cells[_address(r, c)] = fid
    if any(fid not in definitions for fid in cells.values()):
        raise ValueError("native shared formula definition is missing")
    return {cell: copy.deepcopy(definitions[fid]) for cell, fid in cells.items()}


def native_formula_a1(native_formula, cell):
    """Render the observed limited native AST; tokens must independently agree.

    Only table-local relative single-cell refs, arithmetic, grouping, SUM and
    IFERROR are supported. Unknown functions/refs fail instead of being guessed.
    """
    formula = _formula(native_formula)
    row, col, end_row, end_col = _bounds(cell)
    if (row, col) != (end_row, end_col):
        raise ValueError("formula origin must be one cell")
    refs = {}
    for name, ref in formula["refs"].items():
        if (not isinstance(name, str) or not isinstance(ref, dict)
                or set(ref) != {"type", "col", "colCount", "row", "rowCount"}
                or ref["type"] != 256 or ref["rowCount"] != 1 or ref["colCount"] != 1
                or type(ref["row"]) is not int or type(ref["col"]) is not int):
            raise ValueError("unsupported native formula reference")
        if row + ref["row"] < 1 or col + ref["col"] < 1:
            raise ValueError("native formula reference is outside the sheet")
        refs[name] = _address(row + ref["row"], col + ref["col"])
    stack, used = [], set()
    for token in formula["tree"]:
        if not isinstance(token, str):
            raise ValueError("invalid native formula tree token")
        if token in refs:
            stack.append((refs[token], 3))
            used.add(token)
        elif re.fullmatch(r"D-?\d+(?:\.\d+)?", token):
            stack.append((token[1:], 3))
        elif token in {"OB+", "OB-", "OB*", "OB/"} and len(stack) >= 2:
            right, left = stack.pop(), stack.pop()
            op, precedence = token[-1], 2 if token[-1] in "*/" else 1
            a = f"({left[0]})" if left[1] < precedence else left[0]
            b = f"({right[0]})" if right[1] <= precedence else right[0]
            stack.append((a + op + b, precedence))
        elif token == "OG1" and stack:
            stack.append(("(" + stack.pop()[0] + ")", 3))
        elif token in {"F:IFERROR:2", "F:SUM:2"} and len(stack) >= 2:
            right, left = stack.pop(), stack.pop()
            stack.append((token.split(":")[1] + "(" + left[0] + "," + right[0] + ")", 3))
        else:
            raise ValueError("unsupported or malformed native formula tree")
    if len(stack) != 1 or used != set(refs):
        raise ValueError("native formula tree/reference mismatch")
    token_parts = []
    for token in formula["tokens"]:
        if isinstance(token, str) and token in refs:
            token_parts.append(refs[token])
        elif isinstance(token, str) and token.startswith("C"):
            token_parts.append(token[1:])
        else:
            raise ValueError("unsupported native formula display token")
    if "".join(token_parts) != stack[0][0]:
        raise ValueError("native formula tokens disagree with its parsed tree")
    return "=" + stack[0][0]


def _month_boundary(source_cutoff, target_cutoff):
    old, new = date.fromisoformat(source_cutoff), date.fromisoformat(target_cutoff)
    if (new.year * 12 + new.month != old.year * 12 + old.month + 1
            or not 1 <= new.day <= 7):
        raise ValueError("month transition requires the adjacent new month's W1 cutoff")
    return old, new


def _target_number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise ValueError("month target source requires explicit finite nonnegative numbers")
    try:
        number = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValueError("month target source requires explicit finite nonnegative numbers") from exc
    if not number.is_finite() or number < 0:
        raise ValueError("month target source requires explicit finite nonnegative numbers")
    return number


def _validate_month_transition(transition, target_source, *, owner, cutoff,
                               source_ref, source_cutoff):
    keys = {"authorization_ref", "source_ref", "source_cutoff", "target_cutoff", "owner", "target_month", "cells"}
    if (not isinstance(transition, dict) or set(transition) != keys
            or any(not isinstance(transition[k], str) or not transition[k].strip() for k in keys - {"cells"})
            or transition["source_ref"] != source_ref or transition["source_cutoff"] != source_cutoff
            or transition["owner"] != owner or transition["target_cutoff"] != cutoff):
        raise ValueError("month_target_transition requires explicit authority and matching source/owner/cutoffs")
    _, end = _month_boundary(transition["source_cutoff"], transition["target_cutoff"])
    month = end.strftime("%Y-%m")
    if transition["target_month"] != month:
        raise ValueError("month_target_transition target month disagrees with cutoff")
    cells = transition["cells"]
    if (not isinstance(cells, list) or not all(isinstance(c, str) for c in cells)
            or len(set(cells)) != len(cells)):
        raise ValueError("month_target_transition cells must be unique actual target addresses")
    source_keys = {"owner", "month", "source_url", "sheet", "range", "evidence_ref", "evidence_sha256", "targets"}
    if (not isinstance(target_source, dict) or set(target_source) != source_keys
            or any(not isinstance(target_source[k], str) or not target_source[k].strip() for k in source_keys - {"targets"})
            or target_source["owner"] != owner or target_source["month"] != month
            or not re.fullmatch(r"[0-9a-f]{64}", target_source["evidence_sha256"])):
        raise ValueError("month_target_source requires matching owner/month and source evidence binding")
    _bounds(target_source["range"])
    targets = target_source["targets"]
    if (not isinstance(targets, dict) or not {"base", "promotion", "total"} <= set(targets)
            or set(targets) - set(TARGET_METRICS.values())):
        raise ValueError("month_target_source targets require base/promotion/total and only known metrics")
    numbers = {key: _target_number(value) for key, value in targets.items()}
    if numbers["base"] + numbers["promotion"] != numbers["total"]:
        raise ValueError("month target total must equal base plus promotion")
    return numbers


def guard_native_value_write(source_cells, target_range, *, require_commercial=False,
                             values=None, formula_restore=None, source_ref=None,
                             month_target_transition=None, month_target_source=None,
                             owner=None, cutoff=None, source_cutoff=None):
    """Values writes cannot touch native formulas or detected user-owned targets.

    Full original table cells must start at A1. Explicit restoration accepts
    only the exact original formula expressions and approved date transitions;
    it never permits arbitrary formulas. Month targets remain readonly except
    for an explicitly source-bound adjacent-month W1 migration of input cells.
    """
    formulas = native_formula_inventory(source_cells)
    protected, required, date_cells, target_metrics = set(), set(), set(), {}
    for r, row in enumerate(source_cells[:-1], 1):
        if row[0]["text"].strip() in TARGET_HEADERS:
            protected.add(_address(r + 1, 1))
            target_metrics[_address(r + 1, 1)] = TARGET_METRICS[row[0]["text"].strip()]
            date_cells.update(_address(r + 1, c) for c, cell in enumerate(row, 1)
                              if cell["text"].strip() in {"日均消耗", "还需日达成消耗"})
            required.update(_address(r + 1, c) for c, cell in enumerate(row, 1) if cell["text"].strip() in DERIVED_HEADERS)
            if row[0]["text"].strip() == "共计":
                required.update(_address(r + 1, c) for c, cell in enumerate(row, 1) if cell["text"].strip() == "达成消耗")
    if require_commercial and (not protected or not required or required - formulas.keys()):
        raise ValueError("commercial source must retain all native derived formulas; a flattened snapshot is not a template")
    r1, c1, r2, c2 = _bounds(target_range)
    if r2 > len(source_cells) or c2 > len(source_cells[0]):
        raise ValueError("value range is outside the native source snapshot")
    touched = {_address(r, c) for r in range(r1, r2 + 1) for c in range(c1, c2 + 1)}
    migrated, month_numbers = touched & protected, None
    if month_target_transition is not None:
        month_numbers = _validate_month_transition(month_target_transition, month_target_source,
            owner=owner, cutoff=cutoff, source_ref=source_ref, source_cutoff=source_cutoff)
        if set(month_target_transition["cells"]) != migrated:
            raise ValueError("month_target_transition cells must exactly match touched month targets")
        if migrated & formulas.keys():
            raise ValueError("month target native formulas remain readonly; migrate their source inputs only")
        if any(target_metrics[cell] not in month_numbers for cell in migrated):
            raise ValueError("month target source lacks the required target metric")
        if values is None:
            raise ValueError("month_target_transition requires frozen TSV target values")
    elif migrated:
        raise ValueError("value payload would overwrite readonly month targets: " + ",".join(sorted(touched & protected)))
    affected = touched & formulas.keys()
    if formula_restore is None and affected:
        raise ValueError("value payload would overwrite native formula cells: " + ",".join(sorted(touched & formulas.keys())))
    restored, formula_columns = {}, set()
    if formula_restore is not None:
        allowed = {"authorization_ref", "source_ref", "date_transition"}
        if (not isinstance(formula_restore, dict) or set(formula_restore) - allowed
                or not all(isinstance(formula_restore.get(k), str) and formula_restore[k].strip() for k in ("authorization_ref", "source_ref"))
                or formula_restore["source_ref"] != source_ref or not affected):
            raise ValueError("formula_restore requires explicit authorization, matching original source_ref and formula cells")
        transition = formula_restore.get("date_transition")
        if month_target_transition is not None and affected & date_cells:
            if (not isinstance(transition, dict) or not isinstance(transition.get("cells"), list)
                    or not all(isinstance(cell, str) for cell in transition["cells"])
                    or not (affected & date_cells) <= set(transition["cells"])):
                raise ValueError("month transition must advance every touched native date formula")
        if transition is not None:
            if (not isinstance(transition, dict) or set(transition) != {"source_cutoff", "target_cutoff", "cells"}
                    or not all(isinstance(transition[k], str) for k in ("source_cutoff", "target_cutoff"))
                    or not isinstance(transition["cells"], list) or not transition["cells"]
                    or not all(isinstance(c, str) for c in transition["cells"])
                    or len(set(transition["cells"])) != len(transition["cells"])
                    or not set(transition["cells"]) <= affected):
                raise ValueError("date_transition must identify exact changed formula cells within this range")
            if month_target_transition is not None and any(transition[k] != month_target_transition[k] for k in ("source_cutoff", "target_cutoff")):
                raise ValueError("formula and month target transitions must use the same cutoffs")
            for cell in transition["cells"]:
                formulas[cell] = advance_native_date_formula(formulas[cell], transition["source_cutoff"], transition["target_cutoff"],
                    allow_month_transition=month_target_transition is not None)
        if values is None:
            raise ValueError("formula_restore requires the frozen formula TSV values")
    if values is not None:
        if (not isinstance(values, list) or len(values) != r2 - r1 + 1
                or any(not isinstance(r, list) or len(r) != c2 - c1 + 1 for r in values)):
            raise ValueError("native guard values shape differs from target range")
        for ri, data in enumerate(values):
            for ci, value in enumerate(data):
                cell = _address(r1 + ri, c1 + ci)
                if cell in migrated and month_numbers is not None:
                    if _target_number(value) != month_numbers[target_metrics[cell]]:
                        raise ValueError(f"month target {cell} differs from its frozen source value")
                elif formula_restore is not None and cell in affected:
                    expected = native_formula_a1(formulas[cell], cell)
                    if value != expected:
                        raise ValueError(f"formula_restore {cell} must exactly match the original native formula: {expected}")
                    restored[cell] = expected
                    formula_columns.add(ci)
                elif isinstance(value, str) and value.lstrip().startswith("="):
                    raise ValueError(f"arbitrary formula in input cell {cell} is forbidden")
    return {"input_cells": sorted(touched - affected), "formula_cells": formulas, "readonly_cells": sorted(protected), "restored_formulas": restored, "formula_columns": sorted(formula_columns), "migrated_target_cells": sorted(migrated) if month_numbers is not None else []}


def advance_native_date_formula(native_formula, source_cutoff, target_cutoff, *, allow_month_transition=False):
    """Change only a parsed original daily-average/remaining-days formula.

    No regex replacement of arbitrary literals, no inference from displayed
    values. Unknown trees/tokens and month-end division need explicit review.
    """
    old, new = date.fromisoformat(source_cutoff), date.fromisoformat(target_cutoff)
    if (old.year, old.month) != (new.year, new.month):
        if allow_month_transition is not True:
            raise ValueError("cross-month date formula requires a validated month target transition")
        _month_boundary(source_cutoff, target_cutoff)
    elif new < old:
        raise ValueError("date formula advancement requires a non-earlier cutoff")
    formula = _formula(native_formula)
    tree, tokens = formula["tree"], formula["tokens"]
    ref = tree[0] if tree else None
    if not isinstance(ref, str) or ref not in formula["refs"] or set(formula["refs"]) != {ref}:
        raise ValueError("date formula must have exactly one observed reference")
    month_days = monthrange(old.year, old.month)[1]
    new_month_days = monthrange(new.year, new.month)[1]
    if tree == [ref, f"D{old.day}", "OB/"] and tokens == [ref, f"C/{old.day}"]:
        formula["tree"][1] = f"D{new.day}"
        formula["tokens"][1] = f"C/{new.day}"
    elif tree == [ref, f"D{month_days}", f"D{old.day}", "OB-", "OG1", "OB/"] and tokens == [ref, f"C/({month_days}-{old.day})"]:
        if new.day == new_month_days:
            raise ValueError("month-end remaining-days formula needs an explicit not-applicable native treatment")
        formula["tree"][1] = f"D{new_month_days}"
        formula["tree"][2] = f"D{new.day}"
        formula["tokens"][1] = f"C/({new_month_days}-{new.day})"
    else:
        raise ValueError("unrecognized original date formula; do not synthesize or replace literals")
    return formula


def validate_promotion_sources(total, independent, owner, cutoff):
    """Validate evidence assertions, not source truth; return separate revenue metrics."""
    end = date.fromisoformat(cutoff)
    if not isinstance(owner, str) or not owner.strip():
        raise ValueError("promotion owner is required")
    output = {}
    for row, kind, tab, metric in ((total, "aeolus_core", "核心指标", "total_promotion_revenue"), (independent, "aeolus_independent_paid", "独立付费管理", "independent_paid_revenue")):
        if not isinstance(row, dict) or row.get("source_kind") != kind or row.get("tab") != tab:
            raise ValueError(f"{metric}: wrong source/tab; C2 fields and core independent tile are not substitutes")
        if row.get("owner") != owner or row.get("cutoff") != cutoff or row.get("period_start") != end.replace(day=1).isoformat():
            raise ValueError(f"{metric}: owner or month-to-date cutoff mismatch")
        if not all(isinstance(row.get(k), str) and row[k].strip() for k in ("evidence_ref", "field", "dashboard_url")):
            raise ValueError(f"{metric}: missing source field or observation reference")
        if kind == "aeolus_independent_paid":
            validate_date_evidence(row, owner=owner, start=row["period_start"], end=cutoff, cutoff=cutoff)
        try:
            value = Decimal(str(row.get("value")))
        except InvalidOperation as exc:
            raise ValueError(f"{metric}: missing or invalid actual") from exc
        if not value.is_finite():
            raise ValueError(f"{metric}: nonfinite actual")
        output[metric] = value
    return {"owner": owner, "cutoff": cutoff, **output, "metric_basis": "revenue_not_c2_consumption", "evidence_status": "assertions_checked_not_live_verified"}
