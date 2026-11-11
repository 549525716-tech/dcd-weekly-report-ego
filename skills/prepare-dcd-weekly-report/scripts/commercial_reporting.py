"""Run-scoped commercial reconciliation and consumer checks; no live I/O.

Assertions and payloads are checked, not the truth of their source references.
Raw C2 values are never altered, and this contract grants no target/formula write.
"""
from calendar import monthrange
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import csv
import io
import re

POLICY = "base_plus_aeolus_all_consumers"
ROLE_METRICS = {"upper_total": "actual", "monthly_total": "actual", "prose_actual": "actual",
                "prose_weekly": "weekly", "prose_variance": "variance", "attribution_variance": "variance"}


def _amount(value, name, optional=False):
    if optional and value is None:
        return None
    if isinstance(value, bool) or value is None:
        raise ValueError(f"{name}: amount is missing or boolean")
    try:
        result = Decimal(str(value).replace(",", ""))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError(f"{name}: invalid amount") from exc
    if not result.is_finite():
        raise ValueError(f"{name}: nonfinite amount")
    return result


def build_reporting_contract(*, cutoff, owner, authorization_ref, base, promotion,
                             raw_c2_source, month_target, weekly_actual):
    day = date.fromisoformat(cutoff)
    if not all(isinstance(v, str) and v.strip() for v in (owner, authorization_ref)):
        raise ValueError("canonical reporting requires owner and current authorization_ref")
    sources = {}
    for key, row, kind, owner_key, amount_key in (
        ("base", base, "c2_base_consumption", "scope", "actual"),
        ("promotion", promotion, "aeolus_core", "scope", "actual"),
        ("raw_c2", raw_c2_source, "c2_revenue", "owner", "value"),
    ):
        if (not isinstance(row, dict) or row.get("source_kind") != kind
                or row.get(owner_key) != owner or row.get("cutoff") != cutoff
                or not isinstance(row.get("evidence_ref"), str) or not row["evidence_ref"].strip()):
            raise ValueError(f"{key}: canonical source needs matching owner/cutoff/kind and evidence_ref")
        sources[key] = {"value": str(_amount(row.get(amount_key), key)), "source_kind": kind,
                        "owner": owner, "cutoff": cutoff, "evidence_ref": row["evidence_ref"]}
        if key != "raw_c2":
            value = _amount(row.get("weekly"), key + ".weekly", optional=True)
            sources[key]["weekly"] = None if value is None else str(value)
            sources[key]["weekly_evidence_ref"] = row.get("weekly_evidence_ref")
            if value is not None and (not isinstance(row.get("weekly_evidence_ref"), str) or not row["weekly_evidence_ref"].strip()):
                raise ValueError(f"{key}: weekly actual needs its own same-basis evidence_ref")
    actual = _amount(sources["base"]["value"], "base") + _amount(sources["promotion"]["value"], "promotion")
    target = _amount(month_target, "month_target", optional=True)
    expected = None if target is None else target * day.day / monthrange(day.year, day.month)[1]
    weekly = _amount(weekly_actual, "weekly_actual", optional=True)
    component_weeks = [_amount(sources[k]["weekly"], k + ".weekly", optional=True) for k in ("base", "promotion")]
    expected_weekly = None if None in component_weeks else sum(component_weeks)
    if weekly != expected_weekly:
        raise ValueError("canonical weekly actual must equal verified same-basis component weeks; missing is not zero")
    metrics = {"actual": actual, "weekly": weekly, "expected_to_cutoff": expected,
               "variance": None if expected is None else actual - expected,
               "base_actual": _amount(sources["base"]["value"], "base"),
               "promotion_actual": _amount(sources["promotion"]["value"], "promotion")}
    return {"schema": "commercial-reporting.v1", "policy": POLICY, "owner": owner, "cutoff": cutoff,
            "authorization_ref": authorization_ref, "sources": sources,
            "month_target": None if target is None else str(target),
            "metrics": {k: None if v is None else str(v) for k, v in metrics.items()},
            "raw_c2_minus_reporting_total": str(_amount(sources["raw_c2"]["value"], "raw_c2") - actual),
            "raw_c2_policy": "evidence_only_source_unchanged", "evidence_status": "calculation_only"}


def validate_reporting_contract(contract):
    if not isinstance(contract, dict) or contract.get("schema") != "commercial-reporting.v1" or contract.get("policy") != POLICY:
        raise ValueError("invalid explicit commercial reporting contract")
    try:
        sources = contract["sources"]
        def input_row(key):
            row = dict(sources[key])
            row.update(scope=row["owner"], actual=row["value"])
            return row
        rebuilt = build_reporting_contract(cutoff=contract["cutoff"], owner=contract["owner"],
            authorization_ref=contract["authorization_ref"], base=input_row("base"), promotion=input_row("promotion"),
            raw_c2_source=sources["raw_c2"], month_target=contract["month_target"], weekly_actual=contract["metrics"]["weekly"])
    except (KeyError, TypeError) as exc:
        raise ValueError("commercial reporting contract is incomplete") from exc
    if contract != rebuilt:
        raise ValueError("commercial reporting contract does not reconcile to its original inputs")
    return rebuilt


def validate_commercial_consumers(contract, consumers, *, require_complete=True):
    """Check actual readbacks or frozen consumers, including declared display rounding.

    Each consumer: role/metric/value/precision/owner/cutoff. Complete acceptance
    requires upper/lower/prose totals and any available weekly/variance metrics.
    This does not attest that a supplied consumer came from a live saved page.
    """
    validate_reporting_contract(contract)
    if not isinstance(consumers, list) or not consumers:
        raise ValueError("commercial consumer evidence is required")
    seen = set()
    for row in consumers:
        if not isinstance(row, dict) or not isinstance(row.get("role"), str) or not row["role"]:
            raise ValueError("commercial consumer role is required")
        role, metric = row["role"], row.get("metric")
        if role in seen:
            raise ValueError(f"duplicate commercial consumer role: {role}")
        seen.add(role)
        if row.get("owner") != contract["owner"] or row.get("cutoff") != contract["cutoff"]:
            raise ValueError(f"{role}: consumer owner/cutoff mismatch")
        if role not in ROLE_METRICS or metric not in contract["metrics"] or ROLE_METRICS[role] != metric:
            raise ValueError(f"{role}: consumer metric mismatch")
        precision = row.get("precision")
        if type(precision) is not int or not 0 <= precision <= 6:
            raise ValueError(f"{role}: precision must be an integer from 0 to 6")
        expected = _amount(contract["metrics"][metric], metric)
        actual = _amount(row.get("value"), role)
        unit = Decimal(1).scaleb(-precision)
        if actual != expected.quantize(unit, rounding=ROUND_HALF_UP):
            raise ValueError(f"{role}: value differs from canonical {metric} at display precision {precision}")
    required = {"upper_total", "monthly_total", "prose_actual"}
    if contract["metrics"]["weekly"] is not None:
        required.add("prose_weekly")
    if contract["metrics"]["variance"] is not None:
        required.update({"prose_variance", "attribution_variance"})
    if require_complete and not required <= seen:
        raise ValueError("missing canonical commercial consumers: " + ",".join(sorted(required - seen)))
    return {"policy": POLICY, "checked_roles": sorted(seen), "evidence_status": "consumer_assertions_checked_not_live_verified"}


def validate_bound_commercial_metrics(contract, bindings, *, text=None, matrix=None):
    """Extract amounts from the actual frozen or observed payload, not claimed values."""
    if not isinstance(bindings, list) or not bindings:
        raise ValueError("canonical commercial writes require nonempty commercial_metrics bindings")
    consumers = []
    components = set()
    for binding in bindings:
        if not isinstance(binding, dict):
            raise ValueError("invalid commercial metric binding")
        if "cell" in binding:
            cell = binding["cell"]
            if not isinstance(cell, list) or len(cell) != 2 or any(type(v) is not int or v < 0 for v in cell):
                raise ValueError("commercial cell must be zero-based [row, column]")
            try:
                value = matrix[cell[0]][cell[1]]
            except (TypeError, IndexError) as exc:
                raise ValueError("commercial cell is outside the payload") from exc
        else:
            prefix, suffix = binding.get("prefix"), binding.get("suffix")
            if not isinstance(text, str) or not all(isinstance(v, str) and v for v in (prefix, suffix)):
                raise ValueError("commercial prose binding needs final text and exact prefix/suffix")
            matches = re.findall(re.escape(prefix) + r"\s*([+-]?\d[\d,]*(?:\.\d+)?)\s*" + re.escape(suffix), text)
            if len(matches) != 1:
                raise ValueError("commercial prose amount must match exactly once")
            value = matches[0]
        if "source_component" in binding:
            component = binding["source_component"]
            if (component not in {"base", "promotion"} or component in components
                    or set(binding) != {"source_component", "metric", "precision", "cell"}
                    or binding["metric"] != component + "_actual" or binding["cell"] != [0, 0]
                    or matrix is None or len(matrix) != 1 or len(matrix[0]) != 1):
                raise ValueError("source component binding must be one exact base/promotion input cell")
            validate_reporting_contract(contract)
            precision = binding["precision"]
            if type(precision) is not int or not 0 <= precision <= 6:
                raise ValueError("source component precision must be 0..6")
            expected = _amount(contract["metrics"][binding["metric"]], "source component").quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP)
            if _amount(value, "bound source component") != expected:
                raise ValueError("source component differs from its canonical source")
            components.add(component)
            continue
        sign = binding.get("sign", 1)
        if type(sign) is not int or sign not in (-1, 1):
            raise ValueError("commercial sign must be 1 or -1")
        consumers.append({k: binding.get(k) for k in ("role", "metric", "precision")} |
            {"value": _amount(value, "bound commercial amount") * sign, "owner": contract["owner"], "cutoff": contract["cutoff"]})
    result = (validate_commercial_consumers(contract, consumers, require_complete=False) if consumers else
              {"policy": POLICY, "checked_roles": [], "evidence_status": "source_components_checked_not_live_verified"})
    result["consumers"] = consumers
    return result


def _pointer(document, pointer):
    if not isinstance(pointer, str) or not pointer.startswith("/"):
        raise ValueError("consumer map requires an absolute payload_pointer")
    result = document
    try:
        for token in pointer[1:].split("/"):
            key = token.replace("~1", "/").replace("~0", "~")
            result = result[int(key)] if isinstance(result, list) else result[key]
    except (KeyError, IndexError, TypeError, ValueError) as exc:
        raise ValueError("consumer map payload_pointer does not resolve") from exc
    if not isinstance(result, dict):
        raise ValueError("consumer map payload_pointer must resolve to the full payload object")
    return result


def _match_consumer_intent(group, intent):
    for field in ("task_key", "recipe_id", "scope", "payload_pointer"):
        if intent.get(field) != group[field]:
            raise ValueError(f"canonical consumer location mismatch: {field}")
    if group["recipe_id"] == "sheet_values_v1" and intent.get("target_range") != group.get("target_range"):
        raise ValueError("canonical consumer location mismatch: target_range")
    if "table_id" in group:
        if intent.get("target_table_id") != group["table_id"] or not intent.get("table_identity_ref"):
            raise ValueError("commercial formula input requires its exact frozen native table identity")
        if intent.get("phase") in {"preflight", "postcheck"} and (
                intent.get("observed_target_table_id") != group["table_id"] or not intent.get("observed_table_identity_ref")):
            raise ValueError("commercial formula input requires actual observed native table identity")


def _formula_input_groups(document, contract, row):
    """Only the observed B6=SUM(B2,B4) upper commercial total is supported."""
    from commercial_formula_guard import native_formula_inventory, native_formula_a1
    if (row["role"] != "upper_total" or row["target_range"] != "B6"
            or row.get("original_formula") != "=SUM(B2,B4)" or "payload_pointer" in row or "value" in row
            or row.get("owner") != contract["owner"] or row.get("cutoff") != contract["cutoff"]
            or not isinstance(row.get("table_id"), str) or not row["table_id"].strip()
            or not isinstance(row.get("formula_source_ref"), str) or not row["formula_source_ref"].strip()
            or row["binding"].get("cell") != [0, 0]):
        raise ValueError("commercial formula readback requires the sourced original upper B6=SUM(B2,B4), matching owner/cutoff and native table")
    inputs = row.get("source_inputs")
    if not isinstance(inputs, list) or len(inputs) != 2 or any(not isinstance(v, dict) for v in inputs):
        raise ValueError("commercial formula requires both exact source inputs")
    if {v.get("source_component") for v in inputs} != {"base", "promotion"}:
        raise ValueError("commercial formula requires unique base and promotion inputs")
    groups = []
    for item in inputs:
        component = item["source_component"]
        cell = "B2" if component == "base" else "B4"
        if item.get("cell") != cell or item.get("source_ref") != contract["sources"][component]["evidence_ref"]:
            raise ValueError("commercial formula input cell/source differs from canonical source")
        if item.get("action") == "keep":
            if not isinstance(item.get("evidence_ref"), str) or not item["evidence_ref"].strip():
                raise ValueError("kept commercial formula input needs actual current evidence")
            binding = {"source_component": component, "metric": component + "_actual", "precision": item.get("precision"), "cell": [0, 0]}
            validate_bound_commercial_metrics(contract, [binding], matrix=[[item.get("value")]])
        elif item.get("action") == "write":
            binding = item.get("binding", {})
            if binding.get("source_component") != component or not isinstance(item.get("task_key"), str) or not item["task_key"]:
                raise ValueError("commercial source input requires its own component binding/task")
            payload = _pointer(document, item.get("payload_pointer"))
            guard = payload.get("native_formula_guard", {})
            if guard.get("source_ref") != row["formula_source_ref"] or guard.get("commercial_table") is not True:
                raise ValueError("commercial formula source must match the input original native guard")
            native = native_formula_inventory(guard.get("source_cells"))
            if "B6" not in native or native_formula_a1(native["B6"], "B6") != row["original_formula"]:
                raise ValueError("commercial original native formula does not match B6")
            groups.append({"task_key": item["task_key"], "recipe_id": "sheet_values_v1", "scope": row["scope"],
                           "payload_pointer": item["payload_pointer"], "target_range": cell,
                           "table_id": row["table_id"], "bindings": [binding]})
        else:
            raise ValueError("commercial source input must explicitly write or keep")
    triggers = row.get("trigger_task_keys")
    keys = [g["task_key"] for g in groups]
    if (not keys or len(set(keys)) != len(keys) or not isinstance(triggers, list)
            or len(set(triggers)) != len(triggers) or set(triggers) != set(keys) or row.get("task_key") not in keys):
        raise ValueError("commercial formula requires every unique actual input task and a final trigger")
    return groups


def _formula_consumer(contract, row, observed):
    if (not isinstance(observed, dict) or observed.get("observed_scope") != row["scope"]
            or not observed.get("observed_result_ref") or observed.get("observed_target_table_id") != row["table_id"]
            or not observed.get("observed_table_identity_ref")):
        raise ValueError("commercial formula requires actual scoped same-table readback after its final input")
    cells = observed.get("observed_formula_cells", {})
    cell = cells.get("B6", {})
    if cell.get("formula") != row["original_formula"]:
        raise ValueError("commercial native B6 formula missing, changed or overwritten")
    for item in row["source_inputs"]:
        precision = item.get("binding", {}).get("precision") if item["action"] == "write" else item["precision"]
        binding = {"source_component": item["source_component"], "metric": item["source_component"] + "_actual", "precision": precision, "cell": [0, 0]}
        validate_bound_commercial_metrics(contract, [binding], matrix=[[cells.get(item["cell"], {}).get("value")]])
    precision = row["binding"].get("precision")
    if type(precision) is not int or not 0 <= precision <= 6:
        raise ValueError("commercial formula display precision must be 0..6")
    # Native General may display more decimals than the frozen consumer precision.
    # Normalize only this formula assertion; retain the actual observation verbatim.
    value = _amount(cell.get("value"), "commercial formula readback").quantize(
        Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP)
    return {"role": row["role"], "metric": row["binding"]["metric"], "precision": precision,
            "value": value, "observed_value": cell.get("value"), "owner": contract["owner"], "cutoff": contract["cutoff"]}


def validate_commercial_manifest(document, *, tasks=None, observations=None, intent=None):
    """Mandatory complete frozen map, per-task scope and optional final readbacks.

    The map is source-hash-bound independently of individual payload bindings.
    It includes kept observed consumers; it never invents new write tasks.
    """
    contract = document.get("commercial_reporting")
    validate_reporting_contract(contract)
    if document.get("owner") != contract["owner"] or document.get("cutoff") != contract["cutoff"]:
        raise ValueError("canonical reporting contract owner/cutoff must match its frozen manifest")
    consumer_map = document.get("commercial_consumer_map")
    if not isinstance(consumer_map, list) or not consumer_map:
        raise ValueError("canonical reporting requires the complete frozen commercial_consumer_map")
    roles, groups, consumers, formulas = set(), {}, [], []
    for row in consumer_map:
        if not isinstance(row, dict) or row.get("role") not in ROLE_METRICS or row["role"] in roles:
            raise ValueError("consumer map roles must be unique known commercial roles")
        role, binding = row["role"], row.get("binding")
        roles.add(role)
        if (not isinstance(binding, dict) or binding.get("role") != role
                or binding.get("metric") != ROLE_METRICS[role]):
            raise ValueError("consumer map role/metric binding mismatch")
        scope = row.get("scope")
        if not isinstance(scope, dict) or set(scope) != {"url", "week", "anchor"} or not all(isinstance(v, str) and v.strip() for v in scope.values()):
            raise ValueError("consumer map requires exact url/week/anchor scope")
        expected_recipe = "sheet_values_v1" if role in {"upper_total", "monthly_total"} else "prose_inline_v1"
        if row.get("recipe_id") != expected_recipe:
            raise ValueError("consumer map role is bound to the wrong component type")
        if expected_recipe == "sheet_values_v1" and (not isinstance(row.get("target_range"), str) or not row["target_range"]):
            raise ValueError("sheet consumer map requires its exact target_range")
        if row.get("action") == "formula_readback":
            for group in _formula_input_groups(document, contract, row):
                if group["task_key"] in groups:
                    raise ValueError("commercial formula input task collides with another consumer")
                groups[group["task_key"]] = group
            formulas.append(row)
        elif row.get("action") == "keep":
            if not isinstance(row.get("evidence_ref"), str) or not row["evidence_ref"].strip():
                raise ValueError("kept consumer requires its actual current readback evidence_ref")
            if "precision" in row and row["precision"] != binding.get("precision"):
                raise ValueError("kept consumer precision conflicts with its binding")
            consumers.append({"role": role, "metric": binding["metric"], "precision": binding.get("precision"),
                "value": row.get("value"), "owner": contract["owner"], "cutoff": contract["cutoff"]})
        elif row.get("action") == "write":
            task_key = row.get("task_key")
            if not isinstance(task_key, str) or not task_key:
                raise ValueError("write consumer requires its task_key")
            location = {key: row.get(key) for key in ("task_key", "recipe_id", "scope", "payload_pointer", "target_range")}
            group = groups.setdefault(task_key, {**location, "bindings": []})
            if "table_id" in group:
                raise ValueError("commercial formula source input cannot also be a final consumer write")
            if any(group[key] != value for key, value in location.items()):
                raise ValueError("one consumer task cannot refer to multiple frozen locations")
            group["bindings"].append(binding)
        else:
            raise ValueError("consumer map action must be write, keep or sourced formula_readback")
    for task_key, group in groups.items():
        payload = _pointer(document, group["payload_pointer"])
        bindings = payload.get("commercial_metrics")
        if (not isinstance(bindings, list) or any(not isinstance(v, dict) for v in bindings)
                or sorted(bindings, key=lambda v: str(v.get("role", v.get("source_component")))) != sorted(group["bindings"], key=lambda v: str(v.get("role", v.get("source_component"))))):
            raise ValueError(f"{task_key}: payload commercial_metrics must cover its complete frozen consumer roles")
        if observations is not None:
            observed = observations.get(task_key)
            if (not isinstance(observed, dict) or observed.get("observed_scope") != group["scope"]
                    or not isinstance(observed.get("observed_result_ref"), str) or not observed["observed_result_ref"].strip()):
                raise ValueError(f"{task_key}: final consumer readback and scope evidence are required")
            text = observed.get("observed_text")
            matrix = observed.get("observed_raw_values", observed.get("observed_values"))
        else:
            text, matrix = payload.get("final_body"), None
            if group["recipe_id"] == "sheet_values_v1":
                if not isinstance(payload.get("values_tsv"), str):
                    raise ValueError("canonical sheet payload requires values_tsv")
                matrix = list(csv.reader(io.StringIO(payload["values_tsv"]), delimiter="\t"))
        consumers.extend(validate_bound_commercial_metrics(contract, bindings, text=text, matrix=matrix)["consumers"])
    for row in formulas:
        from commercial_formula_guard import _bounds
        for group in groups.values():
            if group["recipe_id"] != "sheet_values_v1" or any(group["scope"][k] != row["scope"][k] for k in ("url", "week")):
                continue
            top, left, bottom, right = _bounds(group["target_range"])
            if top <= 6 <= bottom and left <= 2 <= right:
                raise ValueError("commercial consumer write intersects protected native formula B6; anchor aliases cannot waive protection")
        if observations is not None:
            consumers.append(_formula_consumer(contract, row, observations.get(row["task_key"])))
        elif intent is not None and intent.get("phase") == "postcheck" and intent.get("task_key") == row["task_key"]:
            consumers.append(_formula_consumer(contract, row, intent))
        else:
            # Source-derived expected value, explicitly not a fabricated live keep/readback.
            precision = row["binding"].get("precision")
            if type(precision) is not int or not 0 <= precision <= 6:
                raise ValueError("commercial formula display precision must be 0..6")
            consumers.append({"role": row["role"], "metric": row["binding"]["metric"], "precision": precision,
                              "value": _amount(contract["metrics"][row["binding"]["metric"]], "formula expectation").quantize(Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP),
                              "owner": contract["owner"], "cutoff": contract["cutoff"]})
    result = validate_commercial_consumers(contract, consumers, require_complete=True)
    if tasks is not None:
        by_task = {task["task_key"]: task for task in tasks}
        if len(by_task) != len(tasks) or set(by_task) != set(groups):
            raise ValueError("canonical batch tasks must exactly cover all frozen write consumers")
        for task_key, group in groups.items():
            _match_consumer_intent(group, by_task[task_key])
        order = list(by_task)
        for row in formulas:
            if row["task_key"] != max(row["trigger_task_keys"], key=order.index):
                raise ValueError("commercial formula readback must follow the final source-input task")
    if intent is not None:
        group = groups.get(intent.get("task_key"))
        if group is None:
            raise ValueError("canonical write task is absent from the frozen consumer map")
        _match_consumer_intent(group, intent)
    result["write_groups"] = groups
    return result
