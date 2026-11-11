#!/usr/bin/env python3
"""Validate evidence of a sheet write after reload.

This is a deterministic local check only. It cannot prove that a webpage really
saved data; it checks that a supplied receipt is internally consistent.
"""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP, localcontext
from pathlib import Path


READBACK_SOURCES = {"cell_formula_bar", "recopied_selection", "visible_cells"}


def _range_shape(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("target_range must be a single A1 range")
    match = re.fullmatch(r"\$?([A-Z]{1,3})\$?(\d+)(?::\$?([A-Z]{1,3})\$?(\d+))?", value.strip().upper())
    if not match:
        raise ValueError("target_range must be one cell or one rectangular A1 range")
    def col_num(col):
        out = 0
        for char in col:
            out = out * 26 + ord(char) - 64
        return out
    c1, r1 = col_num(match.group(1)), int(match.group(2))
    c2, r2 = col_num(match.group(3) or match.group(1)), int(match.group(4) or match.group(2))
    if r1 < 1 or r2 < 1:
        raise ValueError("target_range row numbers must be >= 1")
    if c2 < c1 or r2 < r1:
        raise ValueError("target_range cannot be reversed")
    return r2 - r1 + 1, c2 - c1 + 1


def _parse_time(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must be a nonblank ISO timestamp")
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{label} must be an ISO timestamp") from exc


def _finite_decimal(value, label):
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{label} must be a finite number")
    text = str(value).strip().replace(",", "")
    try:
        number = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"{label} must be a finite number") from exc
    if not number.is_finite():
        raise ValueError(f"{label} must be a finite number")
    return number


def _rectangular(matrix, label):
    if not isinstance(matrix, list) or not matrix:
        raise ValueError(f"{label} must be a non-empty matrix")
    if not all(isinstance(row, list) for row in matrix):
        raise ValueError(f"{label} must be a matrix")
    width = len(matrix[0])
    if width == 0 or any(len(row) != width for row in matrix):
        raise ValueError(f"{label} must be rectangular")
    return len(matrix), width


def _display_equal(expected, observed, spec, label):
    kind = spec.get("kind")
    precision = spec.get("precision")
    if not isinstance(kind, str) or kind not in {"text", "number", "percent"}:
        raise ValueError(f"{label}: column kind must be text, number, or percent")
    if not isinstance(precision, int) or precision < 0 or precision > 12:
        raise ValueError(f"{label}: explicit precision is required")
    if kind == "text":
        if not isinstance(expected, str) or not isinstance(observed, str):
            raise ValueError(f"{label}: text values must remain strings")
        if "allowed_values" in spec:
            allowed = spec["allowed_values"]
            if not isinstance(allowed, list) or not allowed or not all(isinstance(v, str) for v in allowed):
                raise ValueError(f"{label}: allowed_values must contain exact text options")
            if expected not in allowed or observed not in allowed:
                return False
        return expected == observed
    # Preserve missing source values without interpreting blank as zero.
    if kind == "number" and expected == "" and observed == "":
        return True
    if kind == "percent":
        if not isinstance(expected, str) or not isinstance(observed, str):
            return False
        if expected.strip().endswith("%") != observed.strip().endswith("%"):
            return False
        if not expected.strip().endswith("%"):
            return False
        expected = expected.strip()[:-1]
        observed = observed.strip()[:-1]
    try:
        e = _finite_decimal(expected, label + " expected")
        o = _finite_decimal(observed, label + " observed")
    except ValueError:
        return False
    quantum = Decimal(1).scaleb(-precision)
    try:
        with localcontext() as context:
            context.prec = max(50, len(e.as_tuple().digits) * 2, len(o.as_tuple().digits) * 2, precision + 10)
            return e.quantize(quantum, rounding=ROUND_HALF_UP) == o.quantize(quantum, rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError):
        return False


def validate(receipt):
    if not isinstance(receipt, dict):
        return ["receipt must be a JSON object"]
    errors = []
    required = ["target_url", "target_block_or_sheet", "target_range", "frozen_expected", "observed_after_reload", "column_specs", "saved_signal", "saved_at", "reloaded_at", "readback_at", "evidence_ref", "reload_same_target"]
    for key in required:
        if key not in receipt:
            errors.append(f"missing {key}")
    if errors:
        return errors
    if not isinstance(receipt["target_url"], str) or not receipt["target_url"].strip():
        errors.append("target_url must be nonblank")
    if not isinstance(receipt["target_block_or_sheet"], str) or not receipt["target_block_or_sheet"].strip():
        errors.append("target_block_or_sheet must be nonblank")
    try:
        target_shape = _range_shape(receipt["target_range"])
    except ValueError as exc:
        target_shape = None
        errors.append(str(exc))
    if receipt.get("reload_same_target") is not True:
        errors.append("reload_same_target must be true")
    if isinstance(receipt.get("persisted"), bool):
        errors.append("persisted boolean is not proof of persistence")
    if not isinstance(receipt.get("saved_signal"), str) or not receipt["saved_signal"].strip():
        errors.append("saved_signal must be nonblank evidence, not a boolean")
    if not isinstance(receipt.get("evidence_ref"), str) or not receipt["evidence_ref"].strip():
        errors.append("evidence_ref must be nonblank")
    source = receipt.get("readback_source")
    if not isinstance(source, str) or source not in READBACK_SOURCES:
        errors.append("readback_source must be cell_formula_bar, recopied_selection, or visible_cells")
    if receipt.get("clipboard_only") is True or source == "clipboard":
        errors.append("clipboard input is not persisted read-back")
    context = receipt.get("run_context")
    if not isinstance(context, dict) or any(not isinstance(context.get(k), str) or not context[k].strip() for k in ("run_id", "scope_revision", "started_at")):
        errors.append("run_context requires run_id, scope_revision and started_at from this execution")
        context = None
    elif receipt.get("observed_context") != context:
        errors.append("observed_context does not match current run/revision")
    observed_target = receipt.get("observed_target")
    if not isinstance(observed_target, dict):
        errors.append("observed_target metadata is missing")
    else:
        for key in ("target_url", "target_block_or_sheet", "target_range"):
            if observed_target.get(key) != receipt.get(key):
                errors.append(f"observed target metadata mismatch: {key}")
    try:
        times = [_parse_time(receipt[key], key) for key in ("saved_at", "reloaded_at", "readback_at")]
        if any(t.tzinfo is None or t.utcoffset() is None for t in times):
            raise ValueError("saved_at, reloaded_at, and readback_at must include an explicit timezone")
        if not (times[0] <= times[1] <= times[2]):
            errors.append("timestamps must satisfy saved_at <= reloaded_at <= readback_at")
        if context:
            started = _parse_time(context["started_at"], "run_context.started_at")
            if started.tzinfo is None or started.utcoffset() is None:
                errors.append("run_context.started_at must include an explicit timezone")
            elif times[0].tzinfo is not None and times[0] < started:
                errors.append("saved evidence predates this execution; old receipt cannot certify a new revision")
    except ValueError as exc:
        errors.append(str(exc))
    try:
        shape = _rectangular(receipt["frozen_expected"], "frozen_expected")
        observed_shape = _rectangular(receipt["observed_after_reload"], "observed_after_reload")
        if target_shape is not None and shape != target_shape:
            errors.append(f"target_range shape mismatch: range {target_shape}, matrix {shape}")
        if shape != observed_shape:
            errors.append(f"matrix shape mismatch: expected {shape}, got {observed_shape}")
        specs = receipt["column_specs"]
        if not isinstance(specs, list) or len(specs) != shape[1]:
            errors.append("column_specs width must equal matrix width")
        elif any(not isinstance(spec, dict) for spec in specs):
            errors.append("each column_spec must be an object")
        elif any(not isinstance(spec.get("precision"), int) or isinstance(spec.get("precision"), bool) for spec in specs):
            errors.append("column_spec precision must be a non-boolean integer")
        else:
            for r, (expected_row, observed_row) in enumerate(zip(receipt["frozen_expected"], receipt["observed_after_reload"])):
                for c, (expected, observed) in enumerate(zip(expected_row, observed_row)):
                    if not _display_equal(expected, observed, specs[c], f"R{r + 1}C{c + 1}"):
                        errors.append(f"value mismatch at R{r + 1}C{c + 1}")
    except ValueError as exc:
        errors.append(str(exc))
    return errors


def _good():
    return {
        "target_url": "https://example.invalid/doc",
        "target_block_or_sheet": "二、商业化",
        "target_range": "A2:D2",
        "frozen_expected": [["10000", "2500.25", "7499.75", "25.0%"]],
        "observed_after_reload": [["10,000.0", "2,500.3", "7,499.8", "25.0%"]],
        "column_specs": [{"kind": "number", "precision": 0}, {"kind": "number", "precision": 1}, {"kind": "number", "precision": 1}, {"kind": "percent", "precision": 1}],
        "saved_signal": "visible saved/current indicator",
        "saved_at": "2026-09-06T10:00:00+08:00",
        "reloaded_at": "2026-09-06T10:00:02+08:00",
        "readback_at": "2026-09-06T10:00:03+08:00",
        "evidence_ref": "receipt://example/1",
        "reload_same_target": True,
        "readback_source": "visible_cells",
        "observed_target": {"target_url": "https://example.invalid/doc", "target_block_or_sheet": "二、商业化", "target_range": "A2:D2"},
        "run_context": {"run_id": "synthetic-run", "scope_revision": "revision-1", "started_at": "2026-09-06T09:58:00+08:00"},
        "observed_context": {"run_id": "synthetic-run", "scope_revision": "revision-1", "started_at": "2026-09-06T09:58:00+08:00"},
    }


def self_test():
    base = _good()
    assert validate(base) == []
    blank = json.loads(json.dumps(base))
    blank["frozen_expected"][0][1] = ""
    blank["observed_after_reload"][0][1] = ""
    assert validate(blank) == []
    for unexpected in ("0", 0, None, " ", "NaN"):
        blank["observed_after_reload"][0][1] = unexpected
        assert any("value mismatch" in e for e in validate(blank))
    blank["frozen_expected"][0][1] = "0"
    blank["observed_after_reload"][0][1] = ""
    assert any("value mismatch" in e for e in validate(blank))
    cases = []
    def case(name, mutate, fragment):
        item = json.loads(json.dumps(base)); mutate(item); cases.append((name, item, fragment))
    case("ragged expected", lambda x: x.update(frozen_expected=[["a"], ["b", "c"]]), "rectangular")
    case("extra column", lambda x: x["observed_after_reload"][0].append("EXTRA"), "shape mismatch")
    case("range five versus four", lambda x: x.update(target_range="A2:E2", observed_target={"target_url": x["target_url"], "target_block_or_sheet": x["target_block_or_sheet"], "target_range": "A2:E2"}), "target_range shape mismatch")
    case("zero row range", lambda x: x.update(target_range="A0:D0", observed_target={"target_url": x["target_url"], "target_block_or_sheet": x["target_block_or_sheet"], "target_range": "A0:D0"}), "row numbers")
    case("missing readback", lambda x: x.update(observed_after_reload=[]), "non-empty matrix")
    case("old concatenation", lambda x: x["observed_after_reload"][0].__setitem__(0, "123452500.25"), "value mismatch")
    case("wrong sheet", lambda x: x["observed_target"].update(target_block_or_sheet="一、车源"), "target metadata mismatch")
    case("wrong URL", lambda x: x["observed_target"].update(target_url="https://example.invalid/other"), "target metadata mismatch")
    case("no save", lambda x: x.update(saved_signal=True), "saved_signal")
    case("null save evidence", lambda x: x.update(saved_signal=None), "saved_signal")
    case("empty dict evidence", lambda x: x.update(saved_signal={}), "saved_signal")
    case("null evidence ref", lambda x: x.update(evidence_ref=None), "evidence_ref")
    case("read before reload", lambda x: x.update(readback_at="2026-09-06T09:59:59+08:00"), "timestamps")
    case("mixed timezone", lambda x: x.update(reloaded_at="2026-09-06T10:00:02"), "explicit timezone")
    case("NaN", lambda x: x["observed_after_reload"][0].__setitem__(1, "NaN"), "value mismatch")
    case("percent unit swallowed", lambda x: x["observed_after_reload"][0].__setitem__(3, "25.0"), "value mismatch")
    case("leading zero lost", lambda x: x.update(frozen_expected=[["001"]], observed_after_reload=[["1"]], column_specs=[{"kind": "text", "precision": 0}]), "value mismatch")
    case("clipboard", lambda x: x.update(readback_source="clipboard", clipboard_only=True), "clipboard")
    case("unhashable source", lambda x: x.update(readback_source=[]), "readback_source")
    case("persisted bool", lambda x: x.update(persisted=True), "persisted boolean")
    case("nonfinite expected", lambda x: x["frozen_expected"][0].__setitem__(1, "Infinity"), "value mismatch")
    case("null column spec", lambda x: x["column_specs"].__setitem__(0, None), "each column_spec")
    case("unhashable kind", lambda x: x["column_specs"][0].update(kind=[]), "column kind")
    case("boolean precision", lambda x: x["column_specs"][0].update(precision=True), "non-boolean integer")
    case("huge decimal", lambda x: (x["frozen_expected"][0].__setitem__(0, "1e1000000"), x["observed_after_reload"][0].__setitem__(0, "1e1000000")), "value mismatch")
    errors = validate([])
    assert any("JSON object" in error for error in errors)
    for name, fixture, fragment in cases:
        errors = validate(fixture)
        if not any(fragment in error for error in errors):
            raise AssertionError(f"{name}: expected {fragment!r}, got {errors}")
    print(f"{len(cases) + 2} receipt cases passed (local logic only; cannot prove webpage persistence)")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test(); return
    if not args.receipt:
        parser.error("--receipt is required unless --self-test is used")
    errors = validate(json.loads(args.receipt.read_text(encoding="utf-8")))
    if errors:
        for error in errors: print(f"ERROR: {error}")
        raise SystemExit(1)
    print("Sheet write receipt is internally consistent; webpage persistence remains unproven")


if __name__ == "__main__":
    main()
