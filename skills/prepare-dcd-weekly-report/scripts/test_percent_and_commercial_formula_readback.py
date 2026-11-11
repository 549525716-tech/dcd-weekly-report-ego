"""Offline unit-explicit percent and source-linked commercial formula regressions."""
import copy
from test_aeolus_date_evidence import synthetic_date_evidence
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from check_write_intent import check
from commercial_reporting import (validate_commercial_manifest, _formula_consumer,
    validate_commercial_consumers, validate_bound_commercial_metrics)
from test_commercial_reporting import contract, frozen_map
from test_commercial_formula_guard import commercial_cells
from test_weekly_business_contract import fixture
from weekly_business_contract import validate_business_manifest
from run_weekly_batch import _validate_canonical_consumers


def percent_fixture():
    doc, daily, observed = fixture()
    c = doc["weekly_business_contract"]
    c["required_fields"].append("independent_paid")
    c["independent_paid"] = {"kind": "aeolus_independent_paid", "owner": c["owner"],
        "window_start": "2026-10-01", "window_end": c["cutoff"], "url": "https://example.invalid/paid",
        "panel": "独立付费管理", "metric": "独立付费实际", "evidence_ref": "fixture://paid",
        "date_evidence": synthetic_date_evidence(c["owner"], c["cutoff"]),
        "field_inventory": [{"field_id": "ratio", "kind": "dynamic", "metric": "ratio",
                             "value": "0.938755729", "evidence_ref": "fixture://paid-ratio"}]}
    c["slots"].append({"slot_id": "ratio", "metric": "independent_paid.ratio", "action": "write",
        "task_key": "ratio", "recipe_id": "sheet_values_v1", "scope": daily["scope"],
        "target_range": "C2", "payload_pointer": "/tables/ratio",
        "binding": {"cell": [0, 0], "precision": 4, "scale": 1, "format": "percent"}})
    doc["tables"]["ratio"] = {"values_tsv": "93.88%\n"}
    ratio = dict(daily, task_key="ratio", target_range="C2", payload_pointer="/tables/ratio",
                 column_specs=[{"kind": "percent", "precision": 2}])
    observations = {"daily": observed, "ratio": {"observed_scope": daily["scope"],
        "observed_values": [["93.88%"]], "observed_result_ref": "fixture://ratio-readback"}}
    return doc, [daily, ratio], observations


def formula_fixture():
    c = contract()
    monthly_binding = {"role": "monthly_total", "metric": "actual", "precision": 2, "cell": [0, 0]}
    monthly = {"task_key": "monthly", "recipe_id": "sheet_values_v1",
        "scope": {"url": "https://example.invalid/report", "week": "10月W4", "anchor": "block:monthly"},
        "payload_pointer": "/tables/monthly", "target_range": "B4"}
    doc = {"owner": c["owner"], "cutoff": c["cutoff"], "commercial_reporting": c,
        "tables": {"monthly": {"values_tsv": "274194.72\n", "commercial_metrics": [monthly_binding],
                                "native_formula_guard": {"source_ref": "fixture://native", "source_cells": commercial_cells(), "commercial_table": True}}},
        "commercial_consumer_map": frozen_map(monthly, [monthly_binding])}
    upper = next(r for r in doc["commercial_consumer_map"] if r["role"] == "upper_total")
    upper.pop("value")
    upper.pop("evidence_ref")
    upper.update(action="formula_readback", owner=c["owner"], cutoff=c["cutoff"],
        table_id="2797", formula_source_ref="fixture://native", original_formula="=SUM(B2,B4)",
        task_key="promotion", trigger_task_keys=["promotion"], source_inputs=[
            {"source_component": "base", "cell": "B2", "action": "keep", "value": "191244.72",
             "precision": 2, "source_ref": c["sources"]["base"]["evidence_ref"], "evidence_ref": "fixture://current-B2"},
            {"source_component": "promotion", "cell": "B4", "action": "write", "task_key": "promotion",
             "payload_pointer": "/tables/promotion", "source_ref": c["sources"]["promotion"]["evidence_ref"],
             "binding": {"source_component": "promotion", "metric": "promotion_actual", "precision": 2, "cell": [0, 0]}}])
    doc["tables"]["promotion"] = {"values_tsv": "82950\n", "commercial_metrics": [upper["source_inputs"][1]["binding"]],
        "native_formula_guard": {"source_ref": "fixture://native", "source_cells": commercial_cells(), "commercial_table": True}}
    promotion = {"task_key": "promotion", "recipe_id": "sheet_values_v1", "scope": upper["scope"],
        "payload_pointer": "/tables/promotion", "target_range": "B4", "target_table_id": "2797", "table_identity_ref": "fixture://table"}
    observations = {"monthly": {"observed_scope": monthly["scope"], "observed_values": [["274194.72"]], "observed_result_ref": "fixture://monthly"},
        "promotion": {"observed_scope": promotion["scope"], "observed_values": [["82950"]], "observed_result_ref": "fixture://saved",
            "observed_target_table_id": "2797", "observed_table_identity_ref": "fixture://actual-table",
            "observed_formula_cells": {"B6": {"formula": "=SUM(B2,B4)", "value": "274194.72"},
                                       "B2": {"value": "191244.72"}, "B4": {"value": "82950"}}}}
    return doc, [promotion, monthly], observations, upper


class PercentBindingTests(unittest.TestCase):
    def test_frozen_display_and_raw_explicit_percent_pass_half_up(self):
        doc, tasks, observations = percent_fixture()
        validate_business_manifest(doc, tasks=tasks)
        validate_business_manifest(doc, tasks=tasks, observations=observations)
        observations["ratio"]["observed_raw_values"] = [["93.88%"]]
        validate_business_manifest(doc, tasks=tasks, observations=observations)

    def test_bare_numbers_hundredfold_error_wrong_unit_and_rounding_rejected(self):
        for value in ("93.88", "0.9388", "0.9388%", "9388%", "93.87%", "NaN%", "93.88%%"):
            doc, tasks, observations = percent_fixture()
            doc["tables"]["ratio"]["values_tsv"] = value + "\n"
            with self.subTest(value=value), self.assertRaises(ValueError):
                validate_business_manifest(doc, tasks=tasks)
            doc["tables"]["ratio"]["values_tsv"] = "93.88%\n"
            observations["ratio"]["observed_values"] = [[value]]
            with self.assertRaises(ValueError):
                validate_business_manifest(doc, tasks=tasks, observations=observations)

    def test_raw_display_conflict_invalid_binding_spec_and_stale_source_rejected(self):
        for mutate in (
            lambda d,t,o: o["ratio"].update(observed_raw_values=[["0.9388"]]),
            lambda d,t,o: o["ratio"].update(observed_raw_values=[["93.87%"]]),
            lambda d,t,o: t[1].update(column_specs=[{"kind": "number", "precision": 4}]),
            lambda d,t,o: d["weekly_business_contract"]["slots"][-1]["binding"].update(scale=100),
            lambda d,t,o: d["weekly_business_contract"]["slots"][-1]["binding"].update(format="fraction"),
            lambda d,t,o: d["weekly_business_contract"]["independent_paid"].update(window_end="2026-10-16")):
            doc,tasks,observations = percent_fixture()
            mutate(doc,tasks,observations)
            with self.assertRaises(ValueError):
                validate_business_manifest(doc,tasks=tasks,observations=observations)

    def test_real_preflight_postcheck_paths_require_explicit_percent(self):
        doc, tasks, observations = percent_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"percent.json"
            path.write_text(json.dumps(doc))
            task = tasks[1]
            task.update(source_file=str(path),expected_source_sha256=hashlib.sha256(path.read_bytes()).hexdigest())
            self.assertEqual(check(dict(task,phase="preflight",observed_scope=task["scope"],blocked_recipes=[],clipboard_text="93.88%\n")), [])
            self.assertEqual(check(dict(task,phase="postcheck",blocked_recipes=[],**observations["ratio"])), [])


class CommercialFormulaReadbackTests(unittest.TestCase):
    def test_general_formula_display_rounds_only_its_assertion_and_retains_raw_evidence(self):
        from decimal import Decimal
        from weekly_template_v2 import calculate_commercial
        from test_commercial_reporting import inputs
        source = inputs()
        source["base"]["actual"] = "246581.449794"
        source["promotion"]["actual"] = "110051.11"
        current = calculate_commercial(**source)["commercial_reporting"]
        _, _, observations, upper = formula_fixture()
        upper["source_inputs"][0].update(value="246581.449794", precision=6)
        observed = observations["promotion"]
        observed["observed_formula_cells"]["B2"]["value"] = "246581.449794"
        observed["observed_formula_cells"]["B4"]["value"] = "110051.11"
        observed["observed_formula_cells"]["B6"]["value"] = "356632.5598"
        before = copy.deepcopy(observed)
        consumer = _formula_consumer(current, upper, observed)
        self.assertEqual(consumer["value"], Decimal("356632.56"))
        self.assertEqual(consumer["observed_value"], "356632.5598")
        self.assertEqual(observed, before)
        validate_commercial_consumers(current, [consumer], require_complete=False)
        for wrong in ("356633", "356632.55", "356632.5549", "NaN", None):
            changed = copy.deepcopy(observed)
            changed["observed_formula_cells"]["B6"]["value"] = wrong
            with self.subTest(wrong=wrong), self.assertRaises(ValueError):
                validate_commercial_consumers(current, [_formula_consumer(current, upper, changed)], require_complete=False)
        for cell, key, value in (("B6", "formula", "=B2+B4"), ("B2", "value", "246581.45"), ("B4", "value", "110050")):
            changed = copy.deepcopy(observed)
            changed["observed_formula_cells"][cell][key] = value
            with self.subTest(cell=cell, key=key), self.assertRaises(ValueError):
                _formula_consumer(current, upper, changed)
        # Normal numeric writes still require their exact declared precision.
        binding = {"role": "monthly_total", "metric": "actual", "precision": 2, "cell": [0, 0]}
        with self.assertRaises(ValueError):
            validate_bound_commercial_metrics(current, [binding], matrix=[["356632.5598"]])

    def test_general_formula_display_full_manifest_path_retains_observation(self):
        doc, tasks, observations, upper = formula_fixture()
        observations["promotion"]["observed_formula_cells"]["B6"]["value"] = "274194.7201"
        before = copy.deepcopy(observations)
        validate_commercial_manifest(doc, tasks=tasks, observations=observations)
        self.assertEqual(observations, before)

    def test_formula_stays_native_and_final_sources_and_value_are_read_back(self):
        doc,tasks,observations,upper = formula_fixture()
        validate_commercial_manifest(doc,tasks=tasks)
        result = validate_commercial_manifest(doc,tasks=tasks,observations=observations)
        self.assertEqual(len(result["checked_roles"]),6)
        self.assertNotIn("B6",[t["target_range"] for t in tasks])

    def test_wrong_original_formula_source_date_identity_or_input_fail_closed(self):
        changes = [lambda d,t,o,u:u.update(original_formula="=B2+B4"),
            lambda d,t,o,u:u.update(cutoff="2026-10-16"),lambda d,t,o,u:u.update(formula_source_ref="fixture://wrong"),
            lambda d,t,o,u:u.update(target_range="B5"),lambda d,t,o,u:u.update(value="274194.72"),
            lambda d,t,o,u:u["source_inputs"][0].update(value="191244"),
            lambda d,t,o,u:u["source_inputs"][0].update(evidence_ref=""),
            lambda d,t,o,u:u["source_inputs"][1].update(source_ref="fixture://wrong"),
            lambda d,t,o,u:u["source_inputs"][1]["binding"].update(metric="actual"),
            lambda d,t,o,u:t[0].update(target_table_id="wrong"),
            lambda d,t,o,u:u.update(trigger_task_keys=[])]
        for mutate in changes:
            doc,tasks,observations,upper = formula_fixture()
            mutate(doc,tasks,observations,upper)
            with self.assertRaises(ValueError):
                validate_commercial_manifest(doc,tasks=tasks)

    def test_final_missing_formula_source_input_scope_or_old_value_rejected(self):
        changes = [lambda o:o.pop("observed_formula_cells"),lambda o:o.pop("observed_result_ref"),
            lambda o:o.update(observed_target_table_id="wrong"),lambda o:o.pop("observed_table_identity_ref"),
            lambda o:o["observed_formula_cells"]["B6"].update(formula="274194.72"),
            lambda o:o["observed_formula_cells"]["B6"].update(value="282367.75"),
            lambda o:o["observed_formula_cells"].pop("B2"),
            lambda o:o["observed_formula_cells"]["B4"].update(value="1")]
        for mutate in changes:
            doc,tasks,observations,upper = formula_fixture()
            mutate(observations["promotion"])
            with self.assertRaises(ValueError):
                validate_commercial_manifest(doc,tasks=tasks,observations=observations)

    def test_two_inputs_last_task_only_and_order_is_verified(self):
        doc,tasks,observations,upper = formula_fixture()
        base=upper["source_inputs"][0]
        base.clear()
        base.update(source_component="base",cell="B2",action="write",task_key="base",payload_pointer="/tables/base",
                    source_ref=doc["commercial_reporting"]["sources"]["base"]["evidence_ref"],
                    binding={"source_component":"base","metric":"base_actual","precision":2,"cell":[0,0]})
        doc["tables"]["base"] = dict(copy.deepcopy(doc["tables"]["promotion"]),values_tsv="191244.72\n",commercial_metrics=[base["binding"]])
        base_task=dict(tasks[0],task_key="base",payload_pointer="/tables/base",target_range="B2")
        upper["trigger_task_keys"]=["base","promotion"]
        validate_commercial_manifest(doc,tasks=[base_task,*tasks])
        with self.assertRaisesRegex(ValueError,"final source-input"):
            validate_commercial_manifest(doc,tasks=[*tasks,base_task])

    def test_formula_overwrite_via_other_consumer_alias_is_rejected(self):
        doc,tasks,observations,upper=formula_fixture()
        monthly=next(r for r in doc["commercial_consumer_map"] if r["role"]=="monthly_total")
        monthly["target_range"]="B6"
        tasks[1]["target_range"]="B6"
        with self.assertRaisesRegex(ValueError,"protected native formula"):
            validate_commercial_manifest(doc,tasks=tasks)

    def test_real_preflight_postcheck_and_batch_final_paths(self):
        doc,tasks,observations,upper=formula_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/"commercial.json"
            path.write_text(json.dumps(doc))
            wrapped=[]
            for task in tasks:
                task.update(source_file=str(path),expected_source_sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
                            transport="session_explicit_paste",text_format="tsv")
                wrapped.append({"task_key":task["task_key"],"intent":task,"postcheck_observation":observations[task["task_key"]]})
            promo=tasks[0]
            pre=dict(promo,phase="preflight",observed_scope=promo["scope"],blocked_recipes=[],clipboard_text="82950\n",
                     observed_target_table_id="2797",observed_table_identity_ref="fixture://actual")
            self.assertEqual(check(pre),[])
            post=dict(promo,phase="postcheck",blocked_recipes=[],**observations["promotion"])
            self.assertEqual(check(post),[])
            _validate_canonical_consumers(wrapped,final=True)
            post["observed_formula_cells"]["B6"]["value"]="282367.75"
            self.assertTrue(check(post))
            with self.assertRaises(ValueError):
                validate_commercial_manifest(doc,tasks=tasks,observations=observations)


if __name__=="__main__":
    unittest.main()
