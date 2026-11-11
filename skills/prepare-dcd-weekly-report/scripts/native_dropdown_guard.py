#!/usr/bin/env python3
"""One-cell native dropdown option append guard, not a browser sender.

Only the reviewed historical exact label may be appended to the original ten
options. A passing result checks supplied evidence; it does not prove UI truth,
confirm settings, fill a cell, authorize a batch or preserve native tag styling.

Plan schema: native-dropdown-append.v1, operation_id, authorization_ref, owner,
merchant_id, target {document_url,sheet,cell,id_cell,owner_cell,protected_cell,
old_value,protected_value}, source {document_url,sheet,cell,id_cell,owner_cell,
owner,merchant_id,value,evidence_ref}, old_options, append_option.

Observation: before {document_url,sheet,selected_range,id_cell,owner_cell,owner,
merchant_id,target_value,protected_cell,protected_value,old_options,dialog_options,
apply_to_all_same_settings,evidence_ref}. Postcheck also requires after with the
same identity/value fields and target_options/evidence_ref. Metadata postcheck
requires the target value still empty; fill via sheet_values_v1 only afterwards.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re

SCHEMA = "native-dropdown-append.v1"
EXACT_OPTION = "短期掉签"
INHERIT_SCHEMA = "native-dropdown-inherit.v2"


def check_inherited_dropdown(plan, observation, phase):
    """Exact one-cell historical inheritance; never substitute plain text.

    V1 remains unchanged. V2 preserves the target's value, neighbour, settings,
    and every ordered option/color; the source must be that exact prefix plus
    one same-merchant historical option. It only validates supplied evidence.
    """
    try:
        if phase not in {"precheck", "postcheck"}:
            raise ValueError("phase must be precheck or postcheck")
        for key in ("operation_id", "authorization_ref", "owner", "merchant_id"):
            if not _text(plan.get(key)):
                raise ValueError(f"plan.{key} is required")
        if not re.fullmatch(r"[1-9]\d*", plan["merchant_id"]):
            raise ValueError("merchant ID must be exact digits")
        source, target = plan["source"], plan["target"]
        for item in (source, target):
            if not all(_text(item.get(k)) for k in
                       ("document_url", "sheet", "table_identity", "cell", "field_name")):
                raise ValueError("source/target need exact native table, cell and field")
            if item["field_name"] not in {"掉签归因", "下降归因"}:
                raise ValueError("only an existing attribution dropdown is in scope")
            match = re.fullmatch(r"([GHJ])([1-9]\d*)", item["cell"])
            if (not match or item.get("id_cell") != "A" + match[2]
                    or item.get("owner_cell") != "D" + match[2]
                    or item.get("owner") != plan["owner"]
                    or item.get("merchant_id") != plan["merchant_id"]):
                raise ValueError("native cell and same-row ID/owner must match")
            if not _reference(item.get("evidence_ref")):
                raise ValueError("actual source/target evidence is required")
        if source["document_url"] != target["document_url"] or source["field_name"] != target["field_name"]:
            raise ValueError("inheritance must stay in the same document and field")
        column, row = re.fullmatch(r"([GHJ])([1-9]\d*)", target["cell"]).groups()
        if target.get("protected_cell") != {"G": "H", "H": "I", "J": "K"}[column] + row:
            raise ValueError("freeze the adjacent same-row planning cell")
        if not all(isinstance(target.get(k), str) for k in ("value", "protected_value")):
            raise ValueError("explicit original values are required")
        options, extra = target["options"], plan["append_option"]
        if (not isinstance(options, list) or not 1 <= len(options) < 50
                or not isinstance(extra, dict)
                or any(not isinstance(o, dict) or set(o) != {"value", "color"}
                       or not _text(o["value"]) or not _text(o["color"]) for o in options + [extra])):
            raise ValueError("freeze ordered native options with colors")
        values = [o["value"] for o in options + [extra]]
        if len(set(values)) != len(values) or source.get("value") != extra["value"]:
            raise ValueError("append only the exact nonduplicate historical source value")
        if target["value"] and target["value"] not in values[:-1]:
            raise ValueError("original target value must be valid and preserved")
        if source.get("options") != options + [extra]:
            raise ValueError("source must preserve every target option/order/color and add exactly one")
        settings = target["settings"]
        if (not isinstance(settings, dict)
                or set(settings) != {"supportMultipleValues", "ignoreCase", "highlight"}
                or any(type(v) is not bool for v in settings.values())
                or source.get("settings") != settings):
            raise ValueError("source and target native settings must be identical")
        neighbor = plan["neighbor"]
        if (not isinstance(neighbor, dict) or not _text(neighbor.get("cell"))
                or not re.fullmatch(column + r"[1-9]\d*", neighbor["cell"])
                or neighbor["cell"] == target["cell"] or not _reference(neighbor.get("evidence_ref"))
                or any(neighbor.get(k) != target[k] for k in ("document_url", "sheet", "table_identity"))
                or not isinstance(neighbor.get("value"), str)
                or neighbor.get("options") != options or neighbor.get("settings") != settings):
            raise ValueError("freeze a same-table same-rule control cell to detect propagation")
        if not isinstance(observation, dict) or observation.get("operation_id") != plan["operation_id"]:
            raise ValueError("observation must bind this operation")
        identity_keys = ("document_url", "sheet", "table_identity", "cell", "field_name", "id_cell",
                         "owner_cell", "owner", "merchant_id", "value", "protected_cell", "protected_value")
        before = observation["before"]
        if any(before.get(k) != target[k] for k in identity_keys):
            raise ValueError("before identity or original values changed")
        if (before.get("options") != options or before.get("settings") != settings
                or before.get("dialog_options") != options + [extra]
                or before.get("apply_to_all_same_settings") is not False
                or not _reference(before.get("evidence_ref"))):
            raise ValueError("dialog must preserve originals, append once, and disable propagation")
        if phase == "postcheck":
            after = observation["after"]
            if (any(after.get(k) != target[k] for k in identity_keys)
                    or after.get("options") != options + [extra] or after.get("settings") != settings
                    or ("apply_to_all_same_settings" in after and after["apply_to_all_same_settings"] is not False)
                    or not _reference(after.get("evidence_ref"))
                    or after["evidence_ref"] == before["evidence_ref"]):
                raise ValueError("postcheck must freshly verify settings and unchanged cell values")
            actual_neighbor = observation["neighbor_after"]
            if (any(actual_neighbor.get(k) != neighbor[k] for k in
                    ("document_url", "sheet", "table_identity", "cell", "value", "options", "settings"))
                    or not _reference(actual_neighbor.get("evidence_ref"))
                    or actual_neighbor["evidence_ref"] == neighbor["evidence_ref"]):
                raise ValueError("fresh neighbor check must prove no dropdown propagation")
        return []
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        return [str(exc)]


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def _reference(value):
    return _text(value) and not value.lower().startswith(("clipboard:", "paste:"))


def _row(cell, column):
    match = re.fullmatch(column + r"([1-9]\d*)", cell) if isinstance(cell, str) else None
    return match.group(1) if match else None


def check_dropdown_change(plan, observation, phase):
    """Return failures, leaving both inputs unchanged. No files or UI accessed."""
    if isinstance(plan, dict) and plan.get("schema") == INHERIT_SCHEMA:
        return check_inherited_dropdown(plan, observation, phase)
    errors = []
    if phase not in {"precheck", "postcheck"}:
        return ["phase must be precheck or postcheck"]
    if not isinstance(plan, dict) or plan.get("schema") != SCHEMA:
        return ["plan schema must be native-dropdown-append.v1"]
    for key in ("operation_id", "authorization_ref", "owner", "merchant_id"):
        if not _text(plan.get(key)):
            errors.append(f"plan.{key} is required as exact text")
    if not isinstance(plan.get("merchant_id"), str) or not re.fullmatch(r"[1-9]\d*", plan["merchant_id"]):
        errors.append("merchant_id must be an exact nonzero digit string, not a name or placeholder")
    target, source = plan.get("target"), plan.get("source")
    if not isinstance(target, dict) or not isinstance(source, dict):
        return errors + ["plan requires frozen target and historical source objects"]
    row, source_row = _row(target.get("cell"), "G"), _row(source.get("cell"), "H")
    if row is None:
        errors.append("target must be one exact G cell, never another column or a range")
    elif any(target.get(k) != c + row for k, c in (("id_cell", "A"), ("owner_cell", "D"), ("protected_cell", "H"))):
        errors.append("target ID, owner and protected H cells must be on the exact target row")
    if source_row is None or any(source.get(k) != c + source_row for k, c in (("id_cell", "A"), ("owner_cell", "D"))):
        errors.append("historical source must be one exact H cell with same-row A ID and D owner")
    for name, obj in (("target", target), ("source", source)):
        if not all(_text(obj.get(k)) for k in ("document_url", "sheet")):
            errors.append(f"{name} document_url and sheet are required")
    if source.get("document_url") != target.get("document_url"):
        errors.append("historical source and target must be in the same frozen workbook")
    if source.get("owner") != plan.get("owner") or source.get("merchant_id") != plan.get("merchant_id"):
        errors.append("historical source owner and merchant ID must exactly match the target identity")
    if source.get("value") != EXACT_OPTION or plan.get("append_option") != EXACT_OPTION:
        errors.append("append only the exact historical label 短期掉签; no substitute or inferred cause")
    if not _reference(source.get("evidence_ref")):
        errors.append("historical source_cell evidence_ref is required; clipboard input is not evidence")
    if target.get("old_value") != "" or not isinstance(target.get("protected_value"), str):
        errors.append("target G must be explicitly empty and protected H before-value must be a string")
    old = plan.get("old_options")
    if (not isinstance(old, list) or len(old) != 10 or not all(_text(v) for v in old)
            or len(set(old)) != 10 or EXACT_OPTION in old):
        errors.append("freeze exactly ten distinct original options without the appended historical label")
    if errors:
        return errors
    if not isinstance(observation, dict) or observation.get("operation_id") != plan["operation_id"]:
        return ["observation must be bound to the frozen operation_id"]
    expected_options = old + [EXACT_OPTION]

    def identity(obj, name):
        if not isinstance(obj, dict):
            errors.append(f"{name} observation is required")
            return False
        expected = {"document_url": target["document_url"], "sheet": target["sheet"],
            "selected_range": target["cell"], "id_cell": target["id_cell"], "owner_cell": target["owner_cell"],
            "owner": plan["owner"], "merchant_id": plan["merchant_id"], "target_value": "",
            "protected_cell": target["protected_cell"], "protected_value": target["protected_value"]}
        for key, value in expected.items():
            if obj.get(key) != value:
                errors.append(f"{name}.{key} differs from the exact frozen single-cell identity/before-image")
        if not _reference(obj.get("evidence_ref")):
            errors.append(f"{name}.evidence_ref is required; input payload is not readback")
        return True

    before = observation.get("before")
    if identity(before, "before"):
        if before.get("apply_to_all_same_settings") is not False:
            errors.append("before.apply_to_all_same_settings must be the observed boolean false")
        if before.get("old_options") != old:
            errors.append("before.old_options must exactly preserve the frozen ten options and order")
        if before.get("dialog_options") != expected_options:
            errors.append("before.dialog_options must preserve all ten options and append only 短期掉签 at the end")
    if phase == "postcheck":
        after = observation.get("after")
        if identity(after, "after"):
            if isinstance(before, dict) and after.get("evidence_ref") == before.get("evidence_ref"):
                errors.append("after must have a distinct actual post-action evidence_ref, not the precheck observation")
            if after.get("target_options") != expected_options:
                errors.append("after.target_options must equal the original ten plus the single appended exact label")
            if "apply_to_all_same_settings" in after and after["apply_to_all_same_settings"] is not False:
                errors.append("after.apply_to_all_same_settings cannot be true or unknown")
    return errors


def evaluate(plan, observation, phase):
    errors = check_dropdown_change(plan, observation, phase)
    result = {"ok": not errors, "phase": phase, "errors": errors,
              "evidence_status": "assertions_checked_not_live_verified", "writes_performed": 0}
    if not errors:
        result.update(operation_id=plan["operation_id"], owner=plan["owner"], merchant_id=plan["merchant_id"],
            target=plan["target"], expected_options=(plan["target"]["options"] + [plan["append_option"]]
                if plan.get("schema") == INHERIT_SCHEMA else plan["old_options"] + [EXACT_OPTION]),
            status="READY_TO_CONFIRM_ONE_CELL" if phase == "precheck" else "SETTINGS_VERIFIED_VALUE_NOT_WRITTEN")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--plan", required=True)
    parser.add_argument("--expected-plan-sha256", required=True)
    parser.add_argument("--observation", required=True)
    parser.add_argument("--phase", choices=("precheck", "postcheck"), required=True)
    args = parser.parse_args(argv)
    try:
        raw = Path(args.plan).read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if not re.fullmatch(r"[0-9a-fA-F]{64}", args.expected_plan_sha256) or digest != args.expected_plan_sha256.lower():
            raise ValueError("frozen plan SHA-256 mismatch")
        plan = json.loads(raw)
        observation = json.loads(Path(args.observation).read_text(encoding="utf-8"))
        result = evaluate(plan, observation, args.phase)
        result["frozen_plan_sha256"] = digest
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        result = {"ok": False, "phase": args.phase, "errors": [str(exc)], "writes_performed": 0}
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
