#!/usr/bin/env python3
"""Small, local preflight/postcheck guard for weekly-report writes.

The input is one JSON object containing both the write intent and the fresh
UI observation.  This is an evidence-shape check: it does not drive a browser
or prove that a UI observation is genuine.

Common fields
-------------
task_key, recipe_id, scope, observed_scope, phase, blocked_recipes

``scope`` is either ``{"url", "week", "anchor"}`` or
``{"sheet", "range"}``.  ``observed_scope`` must be exactly equal to it.
``phase`` is ``preflight`` or ``postcheck``.

Recipe-specific fields are intentionally explicit.  See the validators below
for the compact contract; no business data is embedded here.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
import tempfile
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from pathlib import Path
from typing import Any

from commercial_formula_guard import guard_native_value_write
from commercial_reporting import validate_bound_commercial_metrics, validate_reporting_contract, validate_commercial_manifest


RECIPES = {
    "sheet_values_v1",
    "sheet_structure_v1",
    "sheet_format_v1",
    "prose_inline_v1",
    "weekly_native_copy_v1",
}
PHASES = {"preflight", "postcheck"}
HEX_SHA256 = re.compile(r"^[0-9a-fA-F]{64}$")
_SELFTEST_DIR: Path | None = None


def _nonblank(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _required_text(intent: dict[str, Any], key: str, errors: list[str]) -> str | None:
    value = intent.get(key)
    if not _nonblank(value):
        errors.append(f"{key} must be a nonblank string")
        return None
    return value


def _scope(value: Any, label: str, errors: list[str]) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        errors.append(f"{label} must be an object")
        return None
    url_form = all(key in value for key in ("url", "week", "anchor"))
    sheet_form = all(key in value for key in ("sheet", "range"))
    if url_form == sheet_form:  # both or neither
        errors.append(f"{label} must use url+week+anchor or sheet+range")
    keys = ("url", "week", "anchor") if url_form else ("sheet", "range")
    if not all(_nonblank(value.get(key)) for key in keys):
        errors.append(f"{label} has blank scope fields")
    return value


def _check_scope(intent: dict[str, Any], errors: list[str]) -> None:
    expected = intent.get("scope")
    if expected is None and "expected_scope" in intent:
        expected = intent.get("expected_scope")
    if expected is None:
        errors.append("missing scope")
        return
    _scope(expected, "scope", errors)
    if "expected_scope" in intent and intent["expected_scope"] != expected:
        errors.append("expected_scope differs from scope")
    observed = intent.get("observed_scope")
    _scope(observed, "observed_scope", errors)
    if isinstance(expected, dict) and isinstance(observed, dict) and expected != observed:
        all_keys = sorted(set(expected) | set(observed))
        for key in all_keys:
            if expected.get(key) != observed.get(key):
                errors.append(f"scope mismatch at field {key}")


def _check_common(intent: Any) -> tuple[list[str], str | None, str | None]:
    if not isinstance(intent, dict):
        return ["intent must be a JSON object"], None, None
    errors: list[str] = []
    task_key = _required_text(intent, "task_key", errors)
    recipe_id = _required_text(intent, "recipe_id", errors)
    phase = _required_text(intent, "phase", errors)
    if recipe_id and recipe_id not in RECIPES:
        errors.append(f"unknown recipe_id: {recipe_id}")
    if phase and phase not in PHASES:
        errors.append(f"phase must be preflight or postcheck")
    _check_scope(intent, errors)
    blocked = intent.get("blocked_recipes", [])
    if not isinstance(blocked, (list, tuple, set)):
        errors.append("blocked_recipes must be a collection")
    elif recipe_id in blocked:
        # Deliberately ignore tab, field, or target changes: the block belongs
        # to the same runtime/component, which this one-intent guard represents.
        errors.append(f"recipe is blocked in this runtime/component: {recipe_id}")
    return errors, recipe_id, phase


def _range_shape(value: Any, label: str, errors: list[str]) -> tuple[int, int] | None:
    if not _nonblank(value):
        errors.append(f"{label} must be a single rectangular A1 range")
        return None
    match = re.fullmatch(
        r"\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?",
        value.strip().upper(),
    )
    if not match:
        errors.append(f"{label} must be a single rectangular A1 range")
        return None

    def column_number(column: str) -> int:
        number = 0
        for char in column:
            number = number * 26 + ord(char) - 64
        return number

    c1, r1 = column_number(match.group(1)), int(match.group(2))
    c2, r2 = column_number(match.group(3) or match.group(1)), int(match.group(4) or match.group(2))
    if r1 < 1 or r2 < 1 or c2 < c1 or r2 < r1:
        errors.append(f"{label} is reversed or has an invalid row")
        return None
    return r2 - r1 + 1, c2 - c1 + 1


def _interval(value: Any, label: str, errors: list[str]) -> tuple[int, int] | None:
    if isinstance(value, dict):
        start, end = value.get("start"), value.get("end")
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        start, end = value
    else:
        errors.append(f"{label} must be [start, end] or an object with start/end")
        return None
    if isinstance(start, bool) or isinstance(end, bool) or not isinstance(start, int) or not isinstance(end, int):
        errors.append(f"{label} bounds must be integers")
        return None
    if start < 1 or end < start:
        errors.append(f"{label} bounds are invalid")
        return None
    return start, end


def _check_bottom_add_rows(intent: dict[str, Any], errors: list[str]) -> None:
    """One visible bottom add-N control, never an invented row-menu selection."""
    if intent.get("operation") != "append_rows" or intent.get("structure_transport") != "bottom_add_rows":
        errors.append("bottom_add_rows requires operation append_rows and its explicit transport")
    before, after, count = (intent.get(k) for k in ("native_rows_before", "native_rows_after", "rows_to_add"))
    valid_counts = all(type(v) is int for v in (before, after, count)) and before >= 1 and count > 0 and after == before + count
    if not valid_counts:
        errors.append("append_rows requires positive exact before/add/after native row counts")
    rows = _interval(intent.get("target_rows"), "target_rows", errors)
    if valid_counts and rows != (before + 1, after):
        errors.append("append_rows may target only the new bottom interval, never header/existing rows")
    target = intent.get("target_range")
    shape = _range_shape(target, "target_range", errors)
    match = re.fullmatch(r"A([1-9][0-9]*):([A-Z]+)([1-9][0-9]*)", str(target))
    if match is None or (valid_counts and [int(match[1]), int(match[3])] != [before + 1, after]):
        errors.append("append_rows target_range must span complete new rows starting in column A")
    existing = intent.get("expected_existing_values")
    valid_existing = (isinstance(existing, list) and bool(existing)
        and all(isinstance(row, list) and bool(row) and all(isinstance(cell, str) for cell in row) for row in existing)
        and len({len(row) for row in existing}) == 1)
    if (not valid_existing or (valid_counts and len(existing) != before)
            or (valid_existing and shape and (shape[0] != count or shape[1] != len(existing[0])))):
        errors.append("append_rows must freeze all original rows including header and the complete column width")
    block = intent.get("expected_native_block_id")
    if not _nonblank(block) or intent.get("observed_native_block_id") != block:
        errors.append("append_rows requires the same freshly observed native table block")
    if intent.get("observed_existing_values") != existing:
        errors.append("append_rows must preserve every original cell including header")
    wanted_count = before if intent.get("phase") == "preflight" else after
    if type(intent.get("observed_native_row_count")) is not int or intent.get("observed_native_row_count") != wanted_count:
        errors.append("append_rows observed native row count differs from the frozen operation phase")
    if intent.get("phase") == "preflight":
        if (intent.get("observed_add_control_block_id") != block
                or type(intent.get("observed_add_rows_count")) is not int or intent.get("observed_add_rows_count") != count):
            errors.append("append_rows requires actual same-table bottom control and exact add-N input")
        ref = intent.get("add_rows_control_result_ref")
        if not _nonblank(ref) or "clipboard" in ref.lower() or ref.lower().startswith("paste:"):
            errors.append("append_rows requires actual bottom-control observation reference")
    elif valid_counts and valid_existing:
        appended = intent.get("observed_appended_values")
        if appended != [[""] * len(existing[0]) for _ in range(count)]:
            errors.append("append_rows postcheck must actually read all newly appended blank cells")


def _check_structure(intent: dict[str, Any], errors: list[str]) -> None:
    if intent.get("operation") == "append_rows" or intent.get("structure_transport") == "bottom_add_rows":
        _check_bottom_add_rows(intent, errors)
    else:
        if intent.get("menu_closed_before_selection") is not True:
            errors.append("menu_closed_before_selection must be true")
        aliases = {
            "selected_row_interval": ("selected_row_interval", "selected_rows"),
            "menu_row_interval": ("menu_row_interval", "menu_rows"),
            "target_rows": ("target_rows",),
        }
        intervals: dict[str, tuple[int, int] | None] = {}
        for canonical, names in aliases.items():
            value = next((intent[name] for name in names if name in intent), None)
            intervals[canonical] = _interval(value, canonical, errors)
        if all(intervals.values()) and len({intervals[name] for name in intervals}) != 1:
            errors.append("selected/menu row intervals must exactly equal target_rows")
    if intent.get("phase") == "postcheck":
        expected = intent.get("expected_anchors")
        observed = intent.get("observed_anchors")
        if expected is None and isinstance(intent.get("observed_result"), dict):
            expected = intent["observed_result"].get("expected_anchors")
        if observed is None and isinstance(intent.get("observed_result"), dict):
            observed = intent["observed_result"].get("anchors")
        if not isinstance(expected, dict) or not isinstance(observed, dict):
            errors.append("postcheck requires expected_anchors and observed_anchors mappings")
            return
        if expected != observed:
            for key in sorted(set(expected) | set(observed)):
                if expected.get(key) != observed.get(key):
                    errors.append(f"anchor mismatch at {key}")
        title_keys = ("new_title", "new_heading", "new_week_heading", "target_heading")
        owner_keys = ("owner", "self", "本人")
        if not any(key in expected and _nonblank(expected[key]) for key in title_keys):
            errors.append("anchors must include a non-empty new title")
        if not any(key in expected and _nonblank(expected[key]) for key in owner_keys):
            errors.append("anchors must include a non-empty owner/self anchor")
        history_keys = ("next_history", "next_historical", "next_history_1", "next_historical_1")
        if not any(key in expected and _nonblank(expected[key]) for key in history_keys):
            errors.append("anchors must include a non-empty next historical title")


def _read_source_hash(intent: dict[str, Any], errors: list[str]) -> None:
    source_file = intent.get("source_file")
    expected = intent.get("expected_source_sha256")
    if not _nonblank(source_file):
        errors.append("source_file must be a nonblank file path")
        return
    if not isinstance(expected, str) or not HEX_SHA256.fullmatch(expected.strip()):
        errors.append("expected_source_sha256 must be a 64-hex SHA-256")
        return
    path = Path(source_file)
    if not path.is_file():
        errors.append("source_file does not exist or is not a regular file")
        return
    actual = hashlib.sha256(path.read_bytes()).hexdigest()
    if actual.lower() != expected.strip().lower():
        errors.append("source_file SHA-256 differs from expected_source_sha256")


def _delimited_matrix(text: Any, format_name: Any, label: str, errors: list[str]) -> list[list[str]] | None:
    if not isinstance(text, str):
        errors.append(f"{label} must be a string")
        return None
    fmt = str(format_name).lower() if format_name is not None else ""
    if fmt not in {"csv", "tsv"}:
        errors.append("text_format must be csv or tsv")
        return None
    try:
        rows = list(csv.reader(io.StringIO(text, newline=""), delimiter="," if fmt == "csv" else "\t", strict=True))
    except csv.Error as exc:
        errors.append(f"{label} is not valid {fmt}: {exc}")
        return None
    if not rows or not rows[0]:
        errors.append(f"{label} must contain a non-empty rectangle")
        return None
    width = len(rows[0])
    if any(len(row) != width for row in rows):
        errors.append(f"{label} must be rectangular")
    return rows


def _json_pointer(document: Any, pointer: Any, errors: list[str]) -> Any:
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        errors.append("payload_pointer/expected_pointer must be a JSON Pointer starting with /")
        return None
    value = document
    for raw_part in pointer[1:].split("/"):
        part = raw_part.replace("~1", "/").replace("~0", "~")
        if isinstance(value, dict) and part in value:
            value = value[part]
        elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
            value = value[int(part)]
        else:
            errors.append(f"JSON pointer does not resolve: {pointer}")
            return None
    return value


def _manifest_document(intent: dict[str, Any], errors: list[str]) -> Any:
    """Load the frozen operation payload; inline expected text is never its authority."""
    source_file = intent.get("source_file")
    try:
        document = json.loads(Path(source_file).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        errors.append(f"values source_file must be a JSON manifest: {exc}")
        return None
    pointer = intent.get("payload_pointer", intent.get("expected_pointer"))
    if not isinstance(pointer, str):
        errors.append("values preflight requires payload_pointer or expected_pointer")
        return None
    return _json_pointer(document, pointer, errors)


def _manifest_payload(intent: dict[str, Any], errors: list[str]) -> tuple[str | None, str | None]:
    resolved = _manifest_document(intent, errors)
    if resolved is None:
        return None, None
    object_is_tsv = isinstance(resolved, dict) and "values_tsv" in resolved
    if isinstance(resolved, dict):
        resolved = resolved.get("values_tsv", resolved.get("expected_text"))
    if not isinstance(resolved, str):
        errors.append("manifest pointer must resolve to a TSV/CSV payload string or an object containing values_tsv")
        return None, None
    fmt = intent.get("text_format")
    pointer = intent.get("payload_pointer", intent.get("expected_pointer"))
    if fmt is None and (pointer.lower().endswith("values_tsv") or object_is_tsv):
        fmt = "tsv"
    return resolved, fmt


def _expected_native_total_rows(intent: dict[str, Any], errors: list[str]) -> int | None:
    inline_value = intent.get("expected_native_total_rows")
    frozen_value = None
    if intent.get("expected_pointer") is not None or intent.get("payload_pointer") is not None:
        resolved = _manifest_document(intent, errors)
        if isinstance(resolved, dict):
            frozen_value = resolved.get("native_total_rows")
    if frozen_value is not None and inline_value is not None and inline_value != frozen_value:
        errors.append("expected_native_total_rows differs from the frozen manifest")
    value = frozen_value if frozen_value is not None else inline_value
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        errors.append("expected_native_total_rows must be a positive integer")
        return None
    return value


def _display_cell_equal(expected: Any, observed: Any, spec: Any) -> bool:
    if not isinstance(spec, dict) or not isinstance(spec.get("kind"), str):
        return False
    kind = spec["kind"]
    precision = spec.get("precision", 0 if kind == "text" else None)
    if not isinstance(precision, int) or isinstance(precision, bool) or precision < 0 or precision > 12:
        return False
    if kind == "text":
        return isinstance(expected, str) and isinstance(observed, str) and expected == observed
    # A source-level missing numeric value stays blank; it is never zero.
    if kind == "number" and expected == "" and observed == "":
        return True
    if kind == "percent":
        if not isinstance(expected, str) or not isinstance(observed, str) or not expected.endswith("%") or not observed.endswith("%"):
            return False
        expected, observed = expected[:-1], observed[:-1]
    if kind not in {"number", "percent"}:
        return False
    # Native accounting display may render a negative number as (5,406).
    # Normalize only the complete observed numeric display, never free text,
    # percentages, or the sealed source payload. Malformed grouping/signs,
    # currency labels and explanatory suffixes remain mismatches.
    if kind == "number" and isinstance(observed, str) and ("(" in observed or ")" in observed):
        if not re.fullmatch(r"\((?:[0-9]+|[1-9][0-9]{0,2}(?:,[0-9]{3})+)(?:\.[0-9]+)?\)", observed):
            return False
        observed = "-" + observed[1:-1]
    try:
        e, o = Decimal(str(expected).replace(",", "")), Decimal(str(observed).replace(",", ""))
        if not e.is_finite() or not o.is_finite():
            return False
        quantum = Decimal(1).scaleb(-precision)
        with localcontext() as context:
            context.prec = max(50, len(e.as_tuple().digits) * 2, len(o.as_tuple().digits) * 2, precision + 10)
            return e.quantize(quantum, rounding=ROUND_HALF_UP) == o.quantize(quantum, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return False


def _check_values(intent: dict[str, Any], phase: str, errors: list[str]) -> None:
    _check_native_formula_protection(intent, errors)
    expected_text = intent.get("expected_text")
    clipboard_text = intent.get("clipboard_text")
    scope = intent.get("scope")
    if isinstance(scope, dict) and "range" in scope:
        if intent.get("target_range") != scope.get("range"):
            errors.append("target_range must exactly equal table scope.range")
    if phase == "preflight":
        frozen_text, frozen_format = _manifest_payload(intent, errors)
        if expected_text is not None and not isinstance(expected_text, str):
            errors.append("expected_text must be a string")
        if isinstance(frozen_text, str) and isinstance(expected_text, str) and expected_text != frozen_text:
            errors.append("expected_text differs from the frozen manifest payload")
        if not isinstance(clipboard_text, str):
            errors.append("clipboard_text must be a string")
        elif isinstance(frozen_text, str) and clipboard_text != frozen_text:
            errors.append("clipboard_text must exactly equal the frozen manifest payload")
        format_name = intent.get("text_format", frozen_format)
        matrix = _delimited_matrix(frozen_text, format_name, "frozen payload", errors)
        _check_allowed_values(matrix, intent.get("column_specs"), errors)
        shape = _range_shape(intent.get("target_range"), "target_range", errors)
        if matrix and shape and (len(matrix), len(matrix[0])) != shape:
            errors.append("delimited expected_text shape differs from target_range")
        if intent.get("transport") != "session_explicit_paste":
            errors.append("transport must be session_explicit_paste; native Copy is not accepted")
    else:
        # Postcheck must bind to the same frozen operation payload.  An inline
        # expected_text and observed matrix are evidence only when they agree
        # with the current manifest, so two self-consistent old strings cannot
        # pass after the source changed.
        frozen_text, frozen_format = _manifest_payload(intent, errors)
        if expected_text is not None and not isinstance(expected_text, str):
            errors.append("expected_text must be a string")
        if not isinstance(frozen_text, str):
            errors.append("postcheck requires a frozen manifest payload")
        elif isinstance(expected_text, str) and expected_text != frozen_text:
            errors.append("expected_text differs from the frozen manifest payload")
        observed = intent.get("observed_values")
        if observed is None and isinstance(intent.get("observed_result"), dict):
            observed = intent["observed_result"].get("values")
        if not isinstance(observed, list) or not all(isinstance(row, list) for row in observed) or not observed:
            errors.append("postcheck requires observed_values from the observed result")
        else:
            matrix = _delimited_matrix(frozen_text, intent.get("text_format", frozen_format), "frozen payload", errors)
            raw_observed = intent.get("observed_raw_values")
            if matrix is not None:
                _check_allowed_values(matrix, intent.get("column_specs"), errors)
                _check_allowed_values(observed, intent.get("column_specs"), errors)
                if raw_observed is not None:
                    if raw_observed != matrix:
                        errors.append("observed_raw_values differ from the frozen rectangle")
                    elif observed != raw_observed:
                        specs = intent.get("column_specs")
                        if not isinstance(specs, list) or len(specs) != len(matrix[0]):
                            errors.append("observed_values conflicts with observed_raw_values")
                        elif len(observed) != len(matrix) or any(len(row) != len(matrix[0]) for row in observed) or any(not _display_cell_equal(expected, actual, specs[col]) for row_expected, row_actual in zip(matrix, observed) for col, (expected, actual) in enumerate(zip(row_expected, row_actual))):
                            errors.append("observed_values conflicts with observed_raw_values under column display rules")
                else:
                    specs = intent.get("column_specs")
                    if isinstance(specs, list) and len(specs) == len(matrix[0]):
                        if len(observed) != len(matrix) or any(len(row) != len(matrix[0]) for row in observed):
                            errors.append("observed_values shape differs from the expected rectangle")
                        elif any(not _display_cell_equal(expected, actual, specs[col]) for row_expected, row_actual in zip(matrix, observed) for col, (expected, actual) in enumerate(zip(row_expected, row_actual))):
                            errors.append("observed_values differ from expected values under column display rules")
                    elif observed != matrix:
                        errors.append("observed_values differ from the expected rectangle")
            expected_total = _expected_native_total_rows(intent, errors)
            if expected_total is not None and intent.get("whole_table_closeout", True) is not False:
                observed_total = intent.get("observed_native_total_rows")
                if isinstance(observed_total, bool) or not isinstance(observed_total, int):
                    errors.append("postcheck requires observed_native_total_rows for whole-table closeout")
                elif observed_total != expected_total:
                    errors.append("observed_native_total_rows differs from expected_native_total_rows")


def _check_native_formula_protection(intent, errors):
    """Protect original native formulas even when the live table was flattened.

    Read only hash-bound source metadata, never an observer's expected formula
    list. Existing author manifests already retain the original table inventory.
    """
    try:
        document = json.loads(Path(intent.get("source_file")).read_text(encoding="utf-8"))
    except (TypeError, OSError, UnicodeDecodeError, json.JSONDecodeError):
        return  # The existing source/payload checks report this failure.
    pointer = intent.get("payload_pointer", intent.get("expected_pointer", ""))
    parts = pointer.split("/") if isinstance(pointer, str) else []
    required = any(part.startswith("consumption_") or part in {"consumption", "monthly_income", "promotion_revenue", "c2_revenue"} for part in parts)
    resolved = _json_pointer(document, pointer, [])
    # A pointer to values_tsv must not bypass metadata on its parent table.
    if isinstance(resolved, str) and len(parts) > 2:
        resolved = _json_pointer(document, "/".join(parts[:-1]), [])
    guard = resolved.get("native_formula_guard") if isinstance(resolved, dict) else None
    restore = resolved.get("formula_restore") if isinstance(resolved, dict) else None
    month_transition = resolved.get("month_target_transition") if isinstance(resolved, dict) else None
    month_source = document.get("month_target_source") if isinstance(document, dict) else None
    if month_transition is not None:
        if guard is None:
            errors.append("month_target_transition requires its explicit original native_formula_guard")
        try:
            evidence_path = Path(month_source["evidence_ref"])
            if (not evidence_path.is_absolute() or not evidence_path.is_file()
                    or hashlib.sha256(evidence_path.read_bytes()).hexdigest() != month_source["evidence_sha256"]):
                raise ValueError("month_target_source evidence file/hash mismatch")
        except (TypeError, KeyError, OSError, ValueError) as exc:
            errors.append(f"month_target_source requires readable hash-bound source evidence: {exc}")
    if restore is not None and guard is None:
        errors.append("formula_restore requires its explicit original native_formula_guard")
    if isinstance(restore, dict) and isinstance(restore.get("date_transition"), dict):
        if not isinstance(document, dict) or document.get("cutoff") != restore["date_transition"].get("target_cutoff"):
            errors.append("formula_restore date transition must match the frozen manifest cutoff")
    values = _delimited_matrix(resolved.get("values_tsv"), "tsv", "native-guard payload", errors) if isinstance(resolved, dict) and "values_tsv" in resolved else None
    snapshots = []
    if guard is not None:
        if not isinstance(guard, dict) or not _nonblank(guard.get("source_ref")):
            errors.append("native_formula_guard requires its original source_ref and full source_cells")
        else:
            snapshots.append((guard.get("source_cells"), bool(guard.get("commercial_table", required))))
    inventory = document.get("table_inventory", {}) if isinstance(document, dict) else {}
    context = intent.get("ui_target_context", {})
    block = context.get("block_id") if isinstance(context, dict) else None
    if block is None and isinstance(intent.get("scope"), dict):
        anchor = intent["scope"].get("anchor", "")
        block = anchor[6:] if isinstance(anchor, str) and anchor.startswith("block:") else None
    if isinstance(inventory, dict):
        for name, table in inventory.items():
            if isinstance(table, dict) and block is not None and table.get("block_id") == block:
                commercial = name in {"consumption", "monthly_income"}
                required = required or commercial
                if commercial:
                    snapshots.append((table.get("source_cells"), commercial))
    if required and not snapshots:
        errors.append("commercial values require a frozen original native_formula_guard or matching table_inventory")
    for cells, commercial in snapshots:
        try:
            result = guard_native_value_write(cells, intent.get("target_range"), require_commercial=required or commercial,
                values=values, formula_restore=restore, source_ref=guard.get("source_ref") if isinstance(guard, dict) else None,
                month_target_transition=month_transition, month_target_source=month_source,
                owner=document.get("owner"), cutoff=document.get("cutoff"),
                source_cutoff=guard.get("source_cutoff") if isinstance(guard, dict) else None)
            if restore is not None:
                specs = intent.get("column_specs")
                for col in result["formula_columns"]:
                    if (not isinstance(specs, list) or col >= len(specs) or not isinstance(specs[col], dict)
                            or specs[col].get("kind") != "text" or specs[col].get("precision") != 0):
                        errors.append(f"formula_restore column {col + 1} requires exact text formula-bar readback")
        except ValueError as exc:
            errors.append(str(exc))


def _check_commercial_reporting(intent, phase, errors):
    """Bind an explicitly selected canonical basis to the actual outgoing/readback amounts."""
    try:
        document = json.loads(Path(intent.get("source_file")).read_text(encoding="utf-8"))
    except (TypeError, OSError, UnicodeDecodeError, json.JSONDecodeError):
        return  # Existing source checks own this failure.
    if not isinstance(document, dict):
        return
    contract = document.get("commercial_reporting")
    override = document.get("source_scope_override", {})
    requested = document.get("canonical_reporting_policy") is not None or (
        isinstance(override, dict) and override.get("c2_revenue_policy") == "raw_source_preserved_reporting_total_unified")
    if contract is None and not requested:
        return
    try:
        validate_reporting_contract(contract)
        if document.get("owner") != contract["owner"] or document.get("cutoff") != contract["cutoff"]:
            raise ValueError("canonical reporting contract owner/cutoff must match its frozen manifest")
        if document.get("canonical_reporting_policy", contract["policy"]) != contract["policy"]:
            raise ValueError("canonical reporting policy conflicts with its contract")
        validate_commercial_manifest(document, intent=intent)
        if phase == "postcheck" and intent.get("recipe_id") != "sheet_values_v1":
            _read_source_hash(intent, errors)
        pointer = intent.get("payload_pointer", intent.get("expected_pointer", ""))
        resolved = _json_pointer(document, pointer, [])
        if isinstance(resolved, str) and isinstance(pointer, str) and "/" in pointer:
            resolved = _json_pointer(document, pointer.rsplit("/", 1)[0], [])
        if not isinstance(resolved, dict):
            raise ValueError("canonical reporting payload must identify its commercial_metrics object")
        bindings = resolved.get("commercial_metrics")
        if intent["recipe_id"] == "sheet_values_v1":
            matrix = (_delimited_matrix(resolved.get("values_tsv"), "tsv", "commercial payload", errors)
                      if phase == "preflight" else intent.get("observed_raw_values", intent.get("observed_values")))
            validate_bound_commercial_metrics(contract, bindings, matrix=matrix)
        else:
            text = intent.get("observed_text")
            if phase == "preflight":
                current = _value_alias(intent, "current_text", "current_old_text")
                selected = _value_alias(intent, "selected_span_text", "selected_text")
                replacement = intent.get("replacement_text")
                start, end = intent.get("selected_span_start"), intent.get("selected_span_end")
                if not all(isinstance(v, str) for v in (current, selected, replacement)):
                    raise ValueError("canonical prose needs a complete observed replacement span")
                if type(start) is int and type(end) is int and 0 <= start <= end <= len(current):
                    text = current[:start] + replacement + current[end:]
                elif current.count(selected) == 1 and selected:
                    text = current.replace(selected, replacement, 1)
                else:
                    raise ValueError("canonical prose needs an unambiguous replacement span")
            validate_bound_commercial_metrics(contract, bindings, text=text)
    except ValueError as exc:
        errors.append(str(exc))


def _check_weekly_business(intent, phase, errors):
    from weekly_business_contract import validate_business_manifest, validate_tag_manifest, guard_protected_targets, _pointer
    try:
        document = json.loads(Path(intent.get("source_file")).read_text(encoding="utf-8"))
    except (TypeError, OSError, UnicodeDecodeError, json.JSONDecodeError):
        return
    if not isinstance(document, dict):
        return
    try:
        guard_protected_targets({}, [intent])
        validate_tag_manifest(document)
    except (ValueError, KeyError, TypeError) as exc:
        errors.append(f"merchant tag archive/binding: {exc}")
    # These bindings are an archive/plan for native UI selection, not TSV cells.
    if (any(isinstance(binding, dict) and binding.get("task_key") == intent.get("task_key") for binding in document.get("native_dropdown_bindings", []))
            and intent.get("recipe_id") == "sheet_values_v1"):
        errors.append("native dropdown labels cannot be sent as plain TSV; use observed native option selection and native-property readback")
    if "weekly_business_contract" not in document:
        return
    try:
        observations = None
        if phase == "postcheck":
            # Validate this task's actual readback; final batch gate checks all.
            validate_business_manifest(document, intent=intent)
            observations = {intent["task_key"]: intent}
            # Other slots still require source validation, but are not readbacks
            # of this one transaction.
            validate_business_manifest(document, intent=intent, observations=observations)
        else:
            validate_business_manifest(document, intent=intent)
            if intent.get("recipe_id") == "prose_inline_v1":
                current = _value_alias(intent, "current_text", "current_old_text")
                selected = _value_alias(intent, "selected_span_text", "selected_text")
                replacement = intent.get("replacement_text")
                start, end = intent.get("selected_span_start"), intent.get("selected_span_end")
                if not all(isinstance(v, str) for v in (current, selected, replacement)):
                    raise ValueError("business prose requires actual current/selected/replacement text")
                if type(start) is int and type(end) is int and 0 <= start <= end <= len(current):
                    outgoing = current[:start] + replacement + current[end:]
                elif selected and current.count(selected) == 1:
                    outgoing = current.replace(selected, replacement, 1)
                else:
                    raise ValueError("business prose replacement is ambiguous")
                if outgoing != _pointer(document, intent["payload_pointer"]).get("final_body"):
                    raise ValueError("actual outgoing prose differs from frozen source-derived final_body")
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        errors.append(f"weekly business contract: {exc}")


def _check_allowed_values(matrix, specs, errors):
    """Freeze actual dropdown options alongside column formatting, not inferred amounts."""
    if not isinstance(specs, list) or not matrix:
        return
    for col, spec in enumerate(specs):
        if not isinstance(spec, dict) or "allowed_values" not in spec:
            continue
        allowed = spec["allowed_values"]
        if spec.get("kind") != "text" or not isinstance(allowed, list) or not allowed or not all(isinstance(v, str) for v in allowed):
            errors.append("allowed_values requires a nonempty list of exact text dropdown options")
        elif any(col >= len(row) or row[col] not in allowed for row in matrix):
            errors.append(f"column {col + 1} value is outside allowed_values")


def _check_format(intent: dict[str, Any], phase: str, errors: list[str]) -> None:
    source = _range_shape(intent.get("source_range"), "source_range", errors)
    target = _range_shape(intent.get("target_range"), "target_range", errors)
    if source and target and source != target:
        errors.append("source_range and target_range must have the same shape")
    if phase == "preflight":
        if intent.get("planned_application") != "canvas_drag_release":
            errors.append("planned_application must be canvas_drag_release")
    else:
        if intent.get("actual_application") != "canvas_drag_release":
            errors.append("actual_application must be canvas_drag_release")
        expected = intent.get("expected_styles")
        observed = intent.get("observed_styles")
        required = ("font", "weight", "border", "wrap", "row_height")
        style_value = lambda value: value is not None and value != "" and value != [] and value != {}
        if not isinstance(expected, dict) or not all(style_value(expected.get(key)) for key in required):
            errors.append("expected_styles must contain non-empty font/weight/border/wrap/row_height")
        if not isinstance(observed, dict):
            errors.append("observed_styles must be an object")
        elif isinstance(expected, dict) and expected != observed:
            errors.append("expected_styles differ from observed_styles")
        if intent.get("name_box_selected") is True or intent.get("selection_only") is True:
            errors.append("name-box/selection-only is not a format application")


def _value_alias(intent: dict[str, Any], *keys: str) -> Any:
    for key in keys:
        if key in intent:
            return intent[key]
    return None


def _native_cell_prose(intent, phase, errors):
    """One observed DOCX table cell is not the document; fail closed elsewhere."""
    cell = intent.get("native_table_cell")
    if cell is None:
        return False
    before_errors = len(errors)
    identity_keys = {"table_record", "cell_record", "cell_textblock_record", "zone_id", "row_index", "column_index"}
    if (not isinstance(cell, dict) or set(cell) != identity_keys | {"source_ref"}
            or any(not _nonblank(cell.get(k)) for k in ("table_record", "cell_record", "cell_textblock_record", "zone_id", "source_ref"))
            or any(type(cell.get(k)) is not int or cell[k] < 0 for k in ("row_index", "column_index"))):
        errors.append("native_table_cell requires exact table/textblock/zone/row/column identity and source_ref")
        return False
    if phase == "postcheck":
        _read_source_hash(intent, errors)
    if not _nonblank(intent.get("source_file")):
        errors.append("native cell requires a hash-bound JSON source_file")
        return False
    payload = _manifest_document(intent, errors)
    fields = {"native_table_cell": "native_table_cell", "expected_old_text": "expected_old_text",
              "expected_selected_span": "expected_selected_span", "replacement_text": "replacement_text",
              "expected_text": "final_body", "expected_span_start": "expected_span_start",
              "expected_span_end": "expected_span_end", "expected_before_inline_style_runs": "expected_before_inline_style_runs",
              "expected_inline_style_runs": "expected_inline_style_runs"}
    if not isinstance(payload, dict) or any(k not in intent or p not in payload or intent[k] != payload[p] for k, p in fields.items()):
        errors.append("native cell intent must exactly match its hash-bound full before/after/span/style payload")
    old, final, replacement = (intent.get(k) for k in ("expected_old_text", "expected_text", "replacement_text"))
    start, end = intent.get("expected_span_start"), intent.get("expected_span_end")
    if (not all(isinstance(v, str) for v in (old, final, replacement)) or not final
            or any(c in v for v in (old, final, replacement) for c in "\r\n\t")
            or type(start) is not int or type(end) is not int or not 0 <= start <= end <= len(old)
            or old[start:end] != intent.get("expected_selected_span") or old[:start] + replacement + old[end:] != final):
        errors.append("native cell requires an exact single-cell before/span/replacement/after transition")
    expected_identity = {k: cell[k] for k in identity_keys}
    actual = intent.get("observed_native_table_cell")
    if (not isinstance(actual, dict) or actual != dict(expected_identity, textblock_count=1, cell_count=1)
            or any(type(actual.get(k)) is not int for k in ("row_index", "column_index", "textblock_count", "cell_count"))
            or not _nonblank(intent.get("native_table_cell_result_ref"))):
        errors.append("native cell requires actual single-cell/single-textblock identity evidence")
    if intent.get("expected_zone_id") != cell["zone_id"]:
        errors.append("native cell expected_zone_id must match the frozen cell zone")
    if phase == "preflight":
        runs = intent.get("expected_before_inline_style_runs")
        actual_runs = intent.get("observed_before_inline_style_runs")
        if not isinstance(runs, list) or not runs or runs != actual_runs:
            errors.append("native cell requires complete actual before style runs, including empty-cell caret style")
        elif isinstance(old, str):
            covered = 0
            for run in runs:
                if (not isinstance(run, dict) or type(run.get("start")) is not int or type(run.get("end")) is not int
                        or run["start"] != covered or not covered <= run["end"] <= len(old)
                        or (run["start"] == run["end"] and old != "") or not (set(run) - {"start", "end"})):
                    errors.append("native cell before style runs must exactly cover the full cell text")
                    break
                covered = run["end"]
            if covered != len(old):
                errors.append("native cell before style runs must exactly cover the full cell text")
        selection = intent.get("observed_cell_selection")
        endpoint = {k: cell[k] for k in ("table_record", "cell_record", "cell_textblock_record", "zone_id")}
        if (type(start) is not int or type(end) is not int or not isinstance(selection, dict)
                or selection.get("range_count") != 1 or type(selection.get("range_count")) is not int
                or type(selection.get("collapsed")) is not bool or selection["collapsed"] != (start == end)
                or selection.get("anchor") != dict(endpoint, offset=start)
                or selection.get("focus") != dict(endpoint, offset=end)
                or any(type(selection.get(k, {}).get("offset")) is not int for k in ("anchor", "focus"))
                or not _nonblank(intent.get("cell_selection_result_ref"))
                or type(intent.get("selected_span_start")) is not int or type(intent.get("selected_span_end")) is not int
                or intent.get("selected_span_start") != start or intent.get("selected_span_end") != end):
            errors.append("native cell selection/caret endpoints must be the exact frozen span in one cell/zone")
    return len(errors) == before_errors


def _check_prose(intent: dict[str, Any], phase: str, errors: list[str]) -> None:
    native_cell = _native_cell_prose(intent, phase, errors)
    if phase == "preflight":
        current = _value_alias(intent, "current_text", "current_old_text")
        old = _value_alias(intent, "expected_old_text", "old_text")
        selected = _value_alias(intent, "selected_span_text", "selected_text")
        expected_selected = _value_alias(intent, "expected_selected_span", "selected_span_text")
        if not isinstance(current, str):
            errors.append("current_text must be a string")
        if not isinstance(old, str):
            errors.append("expected_old_text/old_text must be a string")
        if isinstance(current, str) and isinstance(old, str) and current != old:
            errors.append("current_text must exactly equal the expected old text")
        if not isinstance(selected, str) or not isinstance(expected_selected, str):
            errors.append("selected span text and expected selected span are required strings")
        elif selected != expected_selected:
            errors.append("selected span text must exactly equal expected selected span")
        replacement = intent.get("replacement_text")
        if not isinstance(replacement, str):
            errors.append("replacement_text must be a string")
        if isinstance(current, str) and isinstance(selected, str):
            start = intent.get("selected_span_start")
            end = intent.get("selected_span_end")
            if isinstance(start, int) and isinstance(end, int) and 0 <= start <= end <= len(current):
                if current[start:end] != selected:
                    errors.append("selected span offsets do not match selected span text")
                if start == 0 and end == len(current) and replacement != current and not native_cell:
                    errors.append("full-document short replacement is not allowed")
            elif "selected_span_start" in intent or "selected_span_end" in intent:
                errors.append("selected span offsets must be a valid half-open interval")
            else:
                occurrences = current.count(selected) if selected else 0
                if occurrences == 0:
                    errors.append("selected span text does not occur in current text")
                elif occurrences > 1:
                    errors.append("selected span occurs multiple times; offsets are required")
                elif selected == current and replacement != current:
                    errors.append("full-document short replacement is not allowed")
    else:
        expected_text = intent.get("expected_text")
        observed_text = intent.get("observed_text")
        if not isinstance(expected_text, str) or not isinstance(observed_text, str):
            errors.append("postcheck requires expected_text and observed_text strings")
        elif expected_text != observed_text:
            errors.append("observed_text differs from expected_text")
        expected_runs = intent.get("expected_inline_style_runs")
        observed_runs = intent.get("observed_inline_style_runs")
        if not isinstance(expected_runs, list) or not isinstance(observed_runs, list) or not expected_runs or not observed_runs:
            errors.append("postcheck requires nonempty inline style runs, including explicit default style")
        elif expected_runs != observed_runs:
            errors.append("observed inline style runs differ from expected runs")
        else:
            spans = []
            for run in expected_runs:
                if (not isinstance(run, dict) or type(run.get("start")) is not int
                        or type(run.get("end")) is not int
                        or not isinstance(expected_text, str)
                        or not 0 <= run["start"] < run["end"] <= len(expected_text)
                        or not (set(run) - {"start", "end"})):
                    errors.append("inline style runs require valid text offsets and explicit style attributes")
                    break
                spans.append((run["start"], run["end"]))
            else:
                covered = 0
                for start, end in sorted(spans):
                    if start > covered:
                        break
                    covered = max(covered, end)
                if covered != len(expected_text):
                    errors.append("inline style runs must cover the full checked text, including unbolded text")


def _check_weekly_native_copy(intent: dict[str, Any], phase: str, errors: list[str]) -> None:
    if intent.get("rich_feishu_record") is not True:
        errors.append("rich_feishu_record must be true")
    if not _nonblank(intent.get("source_heading_start")):
        errors.append("source_heading_start must be nonblank")
    if intent.get("right_boundary_exclusion") is not True:
        errors.append("right_boundary_exclusion must be true")
    if phase == "postcheck":
        observed = intent.get("observed_result")
        if not isinstance(observed, dict):
            errors.append("weekly native copy postcheck requires a rich observed_result object")
            return
        if observed.get("rich_feishu_record") is not True:
            errors.append("observed_result.rich_feishu_record must be true")
        if not _nonblank(observed.get("source_heading_start")):
            errors.append("observed_result.source_heading_start must be nonblank")
        if observed.get("right_boundary_exclusion") is not True:
            errors.append("observed_result.right_boundary_exclusion must be true")
        if observed.get("source_heading_start") != intent.get("source_heading_start"):
            errors.append("observed_result.source_heading_start differs from source_heading_start")
        if not isinstance(observed.get("content_blocks"), list) or not observed["content_blocks"]:
            errors.append("observed_result.content_blocks must be a non-empty rich record")


def _require_observed_ref(intent: dict[str, Any], errors: list[str]) -> None:
    ref = intent.get("observed_result_ref")
    if ref is None and isinstance(intent.get("observed_result"), dict):
        ref = intent["observed_result"].get("ref")
    if not _nonblank(ref):
        errors.append("postcheck requires a nonblank observed_result_ref")
        return
    lowered = ref.lower()
    if "clipboard" in lowered or lowered.startswith("paste:"):
        errors.append("clipboard input is not an observed_result_ref")


def check(intent: Any) -> list[str]:
    """Return deterministic failures; return an empty list when checks pass."""
    errors, recipe_id, phase = _check_common(intent)
    if not isinstance(intent, dict) or recipe_id not in RECIPES or phase not in PHASES:
        return errors
    if phase == "preflight" or recipe_id == "sheet_values_v1":
        before = len(errors)
        _read_source_hash(intent, errors)
        for index in range(before, len(errors)):
            errors[index] = f"data: {errors[index]}"
    if phase == "postcheck":
        _require_observed_ref(intent, errors)
    before = len(errors)
    if recipe_id == "sheet_values_v1":
        _check_values(intent, phase, errors)
        category = "payload"
    elif recipe_id == "sheet_structure_v1":
        _check_structure(intent, errors)
        category = "structure"
    elif recipe_id == "sheet_format_v1":
        _check_format(intent, phase, errors)
        category = "style"
    elif recipe_id == "prose_inline_v1":
        _check_prose(intent, phase, errors)
        category = "payload"
    elif recipe_id == "weekly_native_copy_v1":
        _check_weekly_native_copy(intent, phase, errors)
        category = "structure"
    if recipe_id in {"sheet_values_v1", "prose_inline_v1"}:
        _check_commercial_reporting(intent, phase, errors)
        _check_weekly_business(intent, phase, errors)
    for index in range(before, len(errors)):
        errors[index] = f"{category}: {errors[index]}"
    return errors


def _source_file(recipe: str | None = None, phase: str | None = None) -> Path:
    # Self-test fixtures live in one per-run temporary directory.
    suffix = "" if recipe is None else f"_{recipe}_{phase or 'preflight'}"
    root = _SELFTEST_DIR or Path(__file__).parent
    return root / f"write_intent_selftest_source{suffix}.json"


def _base(recipe: str, phase: str = "preflight") -> dict[str, Any]:
    source = _source_file(recipe, phase)
    if recipe == "sheet_values_v1":
        source.write_text(json.dumps({"tables": {"self": {"values_tsv": "id\tname\n001\t本人\n002\t下个历史\n"}}}), encoding="utf-8")
    else:
        source.write_text("fresh source\n", encoding="utf-8")
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    return {
        "task_key": "selftest-task",
        "recipe_id": recipe,
        "scope": {"url": "https://example.invalid/report", "week": "W1", "anchor": "anchor-a"},
        "observed_scope": {"url": "https://example.invalid/report", "week": "W1", "anchor": "anchor-a"},
        "phase": phase,
        "blocked_recipes": [],
        "source_file": str(source),
        "expected_source_sha256": digest,
    }


def _self_test_cases() -> None:
    """Exercise realistic failures from the four known repeat mistakes."""
    cases = 0

    def expect_bad(intent: dict[str, Any], fragment: str) -> None:
        nonlocal cases
        cases += 1
        failures = check(intent)
        assert any(fragment in failure for failure in failures), (fragment, failures)

    def expect_good(intent: dict[str, Any]) -> None:
        nonlocal cases
        cases += 1
        assert check(intent) == [], check(intent)

    values = _base("sheet_values_v1")
    values.update({"expected_text": "id\tname\n001\t本人\n002\t下个历史\n", "clipboard_text": "id\tname\n001\t本人\n002\t下个历史\n", "text_format": "tsv", "payload_pointer": "/tables/self/values_tsv", "target_range": "A1:B3", "transport": "session_explicit_paste"})
    expect_good(values)
    bad = dict(values, clipboard_text="id\tname\n001\t本人\n002\t旧数据\n")
    expect_bad(bad, "exactly equal")
    expect_bad(dict(values, target_range="A1:C3"), "shape")
    expect_bad(dict(values, transport="native_copy"), "native Copy")
    tsv_multiline = dict(values, expected_text='001\t"line one\nline two"', clipboard_text='001\t"line one\nline two"', text_format="tsv", target_range="A1:B1")
    expect_bad(tsv_multiline, "frozen manifest")
    expect_bad(dict(values, expected_text="old\tdata\n", clipboard_text="old\tdata\n"), "frozen manifest")

    structure = _base("sheet_structure_v1")
    structure.update({"menu_closed_before_selection": True, "selected_row_interval": [10, 12], "menu_row_interval": [10, 12], "target_rows": [10, 12]})
    expect_good(structure)
    expect_bad(dict(structure, selected_row_interval=[10, 12], menu_row_interval=[9, 11]), "exactly equal")
    expect_bad(dict(structure, menu_closed_before_selection=False), "must be true")
    anchors = {"new_title": "本周", "owner": "本人", "next_history": "W-1"}
    struct_post = _base("sheet_structure_v1", "postcheck")
    struct_post.update({"menu_closed_before_selection": True, "selected_row_interval": [10, 12], "menu_row_interval": [10, 12], "target_rows": [10, 12], "expected_anchors": anchors, "observed_anchors": dict(anchors), "observed_result_ref": "ui://observed/structure"})
    expect_good(struct_post)
    expect_bad(dict(struct_post, observed_anchors=dict(anchors, next_history_2="wrong")), "anchor mismatch")

    fmt = _base("sheet_format_v1")
    fmt.update({"source_range": "B2:D4", "target_range": "F8:H10", "planned_application": "canvas_drag_release"})
    expect_good(fmt)
    expect_bad(dict(fmt, planned_application="name_box_selection"), "canvas_drag_release")
    fmt_post = _base("sheet_format_v1", "postcheck")
    styles = {"font": "Arial", "weight": "bold", "border": "thin", "wrap": "on", "row_height": "24"}
    fmt_post.update({"source_range": "B2:D4", "target_range": "F8:H10", "actual_application": "canvas_drag_release", "expected_styles": styles, "observed_styles": dict(styles), "observed_result_ref": "ui://observed/format"})
    expect_good(fmt_post)
    expect_bad(dict(fmt_post, observed_styles=dict(styles, wrap="off")), "differ")
    expect_bad(dict(fmt_post, name_box_selected=True), "name-box")

    prose = _base("prose_inline_v1")
    prose.update({"current_text": "本周报告：本人完成回收。", "expected_old_text": "本周报告：本人完成回收。", "selected_span_text": "完成回收", "expected_selected_span": "完成回收", "selected_span_start": 7, "selected_span_end": 11, "replacement_text": "完成回收并复盘"})
    expect_good(prose)
    expect_bad(dict(prose, current_text="旧版本"), "old text")
    expect_bad(dict(prose, selected_span_text="本周报告：本人完成回收。", expected_selected_span="本周报告：本人完成回收。", selected_span_start=0, selected_span_end=len(prose["current_text"]), replacement_text="短"), "full-document")
    prose_post = _base("prose_inline_v1", "postcheck")
    runs = [{"start": 0, "end": 3, "style": "heading"}, {"start": 3, "end": len("本周报告：本人完成回收并复盘。"), "bold": False}]
    prose_post.update({"expected_text": "本周报告：本人完成回收并复盘。", "observed_text": "本周报告：本人完成回收并复盘。", "expected_inline_style_runs": runs, "observed_inline_style_runs": list(runs), "observed_result_ref": "ui://observed/prose"})
    expect_good(prose_post)
    expect_bad(dict(prose_post, observed_result_ref="clipboard://old"), "clipboard")
    expect_bad(dict(prose_post, observed_inline_style_runs=[]), "style runs")

    weekly = _base("weekly_native_copy_v1")
    weekly.update({"rich_feishu_record": True, "source_heading_start": "heading://start", "right_boundary_exclusion": True})
    expect_good(weekly)
    expect_bad(dict(weekly, rich_feishu_record=False), "rich_feishu_record")
    weekly_post = _base("weekly_native_copy_v1", "postcheck")
    weekly_post.update({"rich_feishu_record": True, "source_heading_start": "heading://start", "right_boundary_exclusion": True, "observed_result_ref": "ui://observed/rich", "observed_result": {"ref": "ui://observed/rich", "rich_feishu_record": True, "source_heading_start": "heading://start", "right_boundary_exclusion": True, "content_blocks": [{"type": "table"}]}})
    expect_good(weekly_post)
    expect_bad(dict(weekly_post, observed_result={"ref": "ui://observed/rich", "rich_feishu_record": True, "source_heading_start": "heading://start", "right_boundary_exclusion": True, "content_blocks": []}), "content_blocks")
    expect_bad(dict(weekly_post, observed_result="plain text"), "rich observed_result")

    blocked = dict(values, blocked_recipes=["sheet_values_v1"], scope={"sheet": "Sheet 2", "range": "A1:B3"}, observed_scope={"sheet": "Sheet 2", "range": "A1:B3"})
    expect_bad(blocked, "blocked")
    bad_hash = dict(values, expected_source_sha256="0" * 64)
    expect_bad(bad_hash, "SHA-256")
    expect_bad(dict(values, recipe_id="unknown_v1"), "unknown recipe")
    expect_bad(dict(values, observed_scope={"url": "https://example.invalid/report", "week": "W2", "anchor": "anchor-a"}), "scope mismatch")

    # One normal multi-transaction run: freeze each operation before checking
    # it, so a later operation cannot silently change an earlier source hash.
    multi_values = _base("sheet_values_v1")
    multi_values.update({"expected_text": "id\tname\n001\t本人\n002\t下个历史\n", "clipboard_text": "id\tname\n001\t本人\n002\t下个历史\n", "text_format": "tsv", "payload_pointer": "/tables/self/values_tsv", "target_range": "A1:B3", "transport": "session_explicit_paste"})
    multi_structure = _base("sheet_structure_v1")
    multi_structure.update({"menu_closed_before_selection": True, "selected_row_interval": [1, 1], "menu_row_interval": [1, 1], "target_rows": [1, 1]})
    multi_format = _base("sheet_format_v1")
    multi_format.update({"source_range": "A1:B2", "target_range": "D4:E5", "planned_application": "canvas_drag_release"})
    for intent in (multi_values, multi_structure, multi_format):
        expect_good(intent)
    print(f"{cases} write-intent cases passed (local evidence checks only)")


def self_test() -> None:
    global _SELFTEST_DIR
    with tempfile.TemporaryDirectory(prefix="write-intent-selftest-") as directory:
        _SELFTEST_DIR = Path(directory)
        try:
            _self_test_cases()
        finally:
            _SELFTEST_DIR = None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check one weekly-report write intent")
    parser.add_argument("--intent", type=Path, help="JSON intent file")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args(argv)
    if args.self_test:
        self_test()
        return 0
    if not args.intent:
        parser.error("--intent is required unless --self-test is used")
    try:
        intent = json.loads(args.intent.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"ERROR: cannot read intent JSON: {exc}", file=sys.stderr)
        return 1
    errors = check(intent)
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        return 1
    print("PASS: write intent is locally consistent; UI truth and persistence remain unproven")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
