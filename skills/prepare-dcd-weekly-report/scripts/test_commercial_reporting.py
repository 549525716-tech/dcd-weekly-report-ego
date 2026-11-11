"""Canonical commercial consumer regressions using synthetic/offline evidence only."""
import copy
import hashlib
import json
import tempfile
import unittest
from unittest.mock import patch
from decimal import Decimal
from pathlib import Path

from check_write_intent import check
from commercial_reporting import (POLICY, validate_bound_commercial_metrics,
    validate_commercial_consumers, validate_reporting_contract, validate_commercial_manifest)
import run_weekly_batch as batch
from test_commercial_formula_guard import commercial_cells
from weekly_template_v2 import calculate_commercial


def inputs():
    base = {"scope": "owner-a", "cutoff": "2026-10-23", "source_kind": "c2_base_consumption",
            "actual": "191244.72", "weekly": "55798.06", "evidence_ref": "fixture://base",
            "weekly_evidence_ref": "fixture://base-week", "target": "272869"}
    promotion = {"scope": "owner-a", "cutoff": "2026-10-23", "source_kind": "aeolus_core",
                 "actual": "82950", "weekly": "25381", "evidence_ref": "fixture://core",
                 "weekly_evidence_ref": "fixture://core-week", "weekly_source_kind": "aeolus_core", "target": "96235"}
    override = {"owner": "owner-a", "cutoff": "2026-10-23", "authorization_ref": "user://this-run-unification",
                "promotion_source_kind": "aeolus_core", "total_rule": "base_plus_promotion",
                "c2_revenue_policy": "raw_source_preserved_reporting_total_unified"}
    raw = {"owner": "owner-a", "cutoff": "2026-10-23", "source_kind": "c2_revenue",
           "value": "282367.75", "evidence_ref": "fixture://untouched-operating-source"}
    return {"cutoff": "2026-10-23", "base": base, "promotion": promotion, "source_scope_override": override,
            "total_target": "369104", "canonical_reporting_policy": POLICY, "raw_c2_source": raw}


def contract():
    return calculate_commercial(**inputs())["commercial_reporting"]


def consumers():
    return [{"role": role, "metric": metric, "value": value, "precision": precision,
             "owner": "owner-a", "cutoff": "2026-10-23"}
            for role, metric, value, precision in (
                ("upper_total", "actual", "274194.72", 2), ("monthly_total", "actual", "274194.72", 2),
                ("prose_actual", "actual", "274195", 0), ("prose_weekly", "weekly", "81179", 0),
                ("prose_variance", "variance", "343", 0), ("attribution_variance", "variance", "343", 0))]


def frozen_map(intent, bindings):
    rows = []
    by_role = {row["role"]: row for row in bindings}
    for consumer in consumers():
        role = consumer["role"]
        binding = by_role.get(role, {k: consumer[k] for k in ("role", "metric", "precision")})
        sheet = role in {"upper_total", "monthly_total"}
        if sheet:
            binding = {"cell": [0, 0], **binding}
        row = {"role": role, "recipe_id": "sheet_values_v1" if sheet else "prose_inline_v1",
               "scope": {"url": "https://example.invalid/report", "week": "10月W4", "anchor": "fixture:" + role},
               "binding": binding}
        if sheet:
            row["target_range"] = "B6" if role == "upper_total" else "B4"
        if role in by_role:
            row.update({k: intent[k] for k in ("task_key", "recipe_id", "scope", "payload_pointer")})
            if sheet: row["target_range"] = intent["target_range"]
            row["action"] = "write"
        else:
            row.update(action="keep", value=consumer["value"], evidence_ref="fixture://saved-current-" + role)
        rows.append(row)
    return rows


class CanonicalCalculationTests(unittest.TestCase):
    def test_known_difference_is_preserved_and_all_dependencies_recomputed(self):
        data = inputs()
        original = copy.deepcopy(data)
        result = calculate_commercial(**data)
        reporting = result["commercial_reporting"]
        self.assertEqual(reporting["metrics"]["actual"], "274194.72")
        self.assertEqual(reporting["metrics"]["weekly"], "81179.06")
        self.assertEqual(Decimal(reporting["metrics"]["variance"]).quantize(Decimal(".01")), Decimal("343.37"))
        self.assertEqual(reporting["raw_c2_minus_reporting_total"], "8173.03")
        self.assertEqual(reporting["sources"]["raw_c2"]["value"], "282367.75")
        self.assertEqual(reporting["month_target"], "369104")
        self.assertEqual(result["rows"][2]["values"][4], Decimal("94909.28"))
        self.assertTrue(all(row["target_action"] == "keep" for row in result["rows"]))
        self.assertEqual(data, original)
        self.assertEqual(validate_reporting_contract(reporting), reporting)

    def test_policy_never_silently_changes_the_old_separate_override(self):
        data = inputs()
        data["source_scope_override"]["c2_revenue_policy"] = "separate_source_unchanged"
        with self.assertRaisesRegex(ValueError, "override"):
            calculate_commercial(**data)
        data.pop("canonical_reporting_policy")
        data.pop("raw_c2_source")
        result = calculate_commercial(**data)
        self.assertNotIn("commercial_reporting", result)
        self.assertFalse(result["publication_requirements"]["unlabeled_dual_totals_allowed"])

    def test_scope_source_authority_and_weekly_evidence_fail_closed(self):
        for change in ("owner", "cutoff", "raw_missing", "source_kind", "evidence", "weekly_evidence", "authorization", "policy"):
            data = inputs()
            if change in ("owner", "cutoff"): data["raw_c2_source"][change] = "wrong"
            if change == "raw_missing": data["raw_c2_source"] = None
            if change == "source_kind": data["raw_c2_source"]["source_kind"] = "aeolus_core"
            if change == "evidence": data["base"]["evidence_ref"] = ""
            if change == "weekly_evidence": data["base"].pop("weekly_evidence_ref")
            if change == "authorization": data["source_scope_override"]["authorization_ref"] = ""
            if change == "policy": data["canonical_reporting_policy"] = "implicit_global"
            with self.subTest(change=change), self.assertRaises(ValueError):
                calculate_commercial(**data)

    def test_missing_week_is_not_zero_or_old_c2_delta(self):
        data = inputs()
        data["promotion"].pop("weekly")
        result = calculate_commercial(**data)["commercial_reporting"]
        self.assertIsNone(result["metrics"]["weekly"])
        self.assertEqual(validate_reporting_contract(result), result)
        result["metrics"]["weekly"] = "83273.44"
        with self.assertRaisesRegex(ValueError, "weekly"):
            validate_reporting_contract(result)


class ConsumerTests(unittest.TestCase):
    def test_all_real_consumer_roles_and_rounding(self):
        self.assertEqual(len(validate_commercial_consumers(contract(), consumers())["checked_roles"]), 6)

    def test_old_c2_total_week_and_variance_each_fail(self):
        for index, stale in ((0, "282367.75"), (1, "282367.75"), (2, "282368"), (3, "83273"), (4, "8516"), (5, "8516")):
            rows = consumers()
            rows[index]["value"] = stale
            with self.subTest(index=index), self.assertRaisesRegex(ValueError, "differs from canonical"):
                validate_commercial_consumers(contract(), rows)

    def test_missing_duplicate_scope_bad_metric_nonfinite_and_wrong_rounding_fail(self):
        for change in ("missing", "duplicate", "owner", "cutoff", "metric", "unknown_role", "nan", "rounding", "precision"):
            rows = consumers()
            if change == "missing": rows.pop(1)
            if change == "duplicate": rows.append(dict(rows[0]))
            if change in ("owner", "cutoff"): rows[0][change] = "wrong"
            if change == "metric": rows[0]["metric"] = "weekly"
            if change == "unknown_role": rows[0].update(role="whatever", metric="base_actual", value="191244.72")
            if change == "nan": rows[0]["value"] = "NaN"
            if change == "rounding": rows[2]["value"] = "274194"
            if change == "precision": rows[0]["precision"] = True
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_commercial_consumers(contract(), rows)

    def test_contract_cannot_be_relabelled_with_stale_actual_or_variance(self):
        for field in ("actual", "variance", "expected_to_cutoff"):
            data = contract()
            data["metrics"][field] = "282367.75"
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "reconcile"):
                validate_reporting_contract(data)

    def test_literal_prose_binding_and_duplicate_match_fail_closed(self):
        binding = [{"role": "prose_actual", "metric": "actual", "precision": 0, "prefix": "实际完成", "suffix": "元"}]
        validate_bound_commercial_metrics(contract(), binding, text="本月实际完成274195元")
        for text in ("本月实际完成282368元", "本月无金额", "实际完成274195元，实际完成274195元"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                validate_bound_commercial_metrics(contract(), binding, text=text)


class WriteGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "canonical.json"

    def tearDown(self):
        self.temp.cleanup()

    def freeze(self, data, intent):
        self.path.write_text(json.dumps(data))
        intent.update(source_file=str(self.path), expected_source_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest())
        return intent

    def sheet(self, value="274194.72"):
        binding = {"role": "monthly_total", "metric": "actual", "precision": 2, "cell": [0, 0]}
        entry = {"values_tsv": value + "\n", "commercial_metrics": [binding],
                 "native_formula_guard": {"source_ref": "fixture://native-table", "source_cells": commercial_cells(), "commercial_table": True}}
        data = {"owner": "owner-a", "cutoff": "2026-10-23", "commercial_reporting": contract(), "tables": {"c2_revenue": entry}}
        scope = {"url": "https://example.invalid/report", "week": "10月W4", "anchor": "block:monthly"}
        intent = {"task_key": "monthly_total", "recipe_id": "sheet_values_v1", "phase": "preflight", "scope": scope,
                  "observed_scope": scope, "payload_pointer": "/tables/c2_revenue", "target_range": "B4",
                  "transport": "session_explicit_paste", "text_format": "tsv", "clipboard_text": value + "\n"}
        data["commercial_consumer_map"] = frozen_map(intent, [binding])
        return data, self.freeze(data, intent)

    def test_existing_values_entry_checks_actual_payload_and_saved_readback(self):
        data, intent = self.sheet()
        self.assertEqual(check(intent), [])
        intent.update(phase="postcheck", observed_values=[["274194.72"]], observed_result_ref="ui://saved-readback")
        self.assertEqual(check(intent), [])
        intent["observed_values"] = [["282367.75"]]
        self.assertTrue(any("canonical" in error for error in check(intent)))
        _, intent = self.sheet("282367.75")
        self.assertTrue(any("canonical" in error for error in check(intent)))

    def test_missing_bindings_contract_and_pointer_bypass_fail(self):
        for change in ("binding", "contract", "pointer", "scope"):
            data, intent = self.sheet()
            if change == "binding": del data["tables"]["c2_revenue"]["commercial_metrics"]
            if change == "contract":
                del data["commercial_reporting"]
                data["canonical_reporting_policy"] = POLICY
            if change == "pointer":
                intent["payload_pointer"] += "/values_tsv"
                data["tables"]["c2_revenue"]["values_tsv"] = "282367.75\n"
                intent["clipboard_text"] = "282367.75\n"
            if change == "scope": data["owner"] = "other"
            with self.subTest(change=change):
                self.assertTrue(check(self.freeze(data, intent)))

    def test_prose_final_value_is_computed_from_replacement_not_claimed_expected_text(self):
        data = {"owner": "owner-a", "cutoff": "2026-10-23", "commercial_reporting": contract(), "prose": {"monthly": {
            "commercial_metrics": [{"role": "prose_actual", "metric": "actual", "precision": 0, "prefix": "实际完成", "suffix": "元"}]}}}
        scope = {"url": "https://example.invalid/report", "week": "10月W4", "anchor": "block:prose"}
        old, new = "本月实际完成282368元", "本月实际完成274195元"
        intent = {"task_key": "prose_actual", "recipe_id": "prose_inline_v1", "phase": "preflight", "scope": scope,
            "observed_scope": scope, "payload_pointer": "/prose/monthly", "current_text": old, "expected_old_text": old,
            "selected_span_text": "282368", "expected_selected_span": "282368", "replacement_text": "274195", "expected_text": new}
        data["prose"]["monthly"]["final_body"] = new
        data["commercial_consumer_map"] = frozen_map(intent, data["prose"]["monthly"]["commercial_metrics"])
        self.assertEqual(check(self.freeze(data, intent)), [])
        intent["replacement_text"] = "282368"
        self.assertTrue(any("canonical" in error for error in check(intent)))
        intent.update(phase="postcheck", observed_text=new, expected_inline_style_runs=[{"start": 0, "end": len(new), "bold": False}],
            observed_inline_style_runs=[{"start": 0, "end": len(new), "bold": False}], observed_result_ref="ui://saved-prose")
        self.assertEqual(check(intent), [])
        intent.update(expected_text=old, observed_text=old)
        self.assertTrue(any("canonical" in error for error in check(intent)))

    def test_unknown_role_and_valid_role_at_wrong_scope_or_cell_cannot_bypass(self):
        data, intent = self.sheet("191244.72")
        data["tables"]["c2_revenue"]["commercial_metrics"][0].update(role="whatever", metric="base_actual")
        self.assertTrue(check(self.freeze(data, intent)))
        for field, value in (("scope", {"url": "https://example.invalid/report", "week": "10月W4", "anchor": "other"}),
                             ("target_range", "B2"), ("task_key", "other")):
            data, intent = self.sheet()
            intent[field] = value
            if field == "scope": intent["observed_scope"] = value
            with self.subTest(field=field):
                self.assertTrue(any("consumer" in error for error in check(intent)))

    def test_full_frozen_prose_role_map_rejects_omitted_week_and_variance_bindings(self):
        old = "本月实际完成282368元；本周完成83273元；高于进度8516元"
        new = "本月实际完成274195元；本周完成81179元；高于进度343元"
        bindings = [{"role": role, "metric": metric, "precision": 0, "prefix": prefix, "suffix": "元"}
                    for role, metric, prefix in (("prose_actual", "actual", "实际完成"), ("prose_weekly", "weekly", "本周完成"), ("prose_variance", "variance", "高于进度"))]
        scope = {"url": "https://example.invalid/report", "week": "10月W4", "anchor": "prose:combined"}
        intent = {"task_key": "combined", "recipe_id": "prose_inline_v1", "phase": "preflight", "scope": scope,
            "observed_scope": scope, "payload_pointer": "/prose/combined", "current_text": old, "expected_old_text": old,
            "selected_span_text": old[2:], "expected_selected_span": old[2:], "replacement_text": new[2:], "expected_text": new}
        data = {"owner": "owner-a", "cutoff": "2026-10-23", "commercial_reporting": contract(),
            "prose": {"combined": {"commercial_metrics": bindings, "final_body": new}},
            "commercial_consumer_map": frozen_map(intent, bindings)}
        self.assertEqual(check(self.freeze(data, intent)), [])
        data["prose"]["combined"]["commercial_metrics"] = bindings[:1]
        stale = old.replace("282368", "274195")
        data["prose"]["combined"]["final_body"] = stale
        intent.update(replacement_text=stale[2:], expected_text=stale)
        self.assertTrue(any("complete frozen" in error for error in check(self.freeze(data, intent))))
        intent.update(phase="postcheck", observed_text=stale, observed_result_ref="ui://saved-stale",
            expected_inline_style_runs=[{"start": 0, "end": len(stale), "bold": False}],
            observed_inline_style_runs=[{"start": 0, "end": len(stale), "bold": False}])
        self.assertTrue(any("complete frozen" in error for error in check(intent)))

    def test_runner_initialization_and_final_ready_entry_enforce_complete_map(self):
        import argparse
        data, intent = self.sheet()
        intent.pop("phase")
        intent.pop("observed_scope")
        task = {"task_key": intent["task_key"], "stage": "author", "route_key": "fixture/values", "intent": intent}
        plan = {"run_id": "canonical-fixture", "required_task_keys": [task["task_key"]], "tasks": [task]}
        self.assertEqual(len(batch._validate_task_list(plan, self.path)[0]), 1)
        # A map write cannot silently disappear from the actual runner task list.
        extra = next(row for row in data["commercial_consumer_map"] if row["role"] == "prose_actual")
        extra.update(action="write", task_key="missing_prose", payload_pointer="/prose/missing")
        extra["binding"].update(prefix="实际完成", suffix="元")
        data["prose"] = {"missing": {"commercial_metrics": [extra["binding"]], "final_body": "实际完成274195元"}}
        self.freeze(data, intent)
        with self.assertRaisesRegex(batch.BatchError, "exactly cover"):
            batch._validate_task_list(plan, self.path)
        data, intent = self.sheet()
        task["intent"] = intent
        task["status"] = "done"
        state = {"tasks": [task], "plan_variant": "bounded_update"}
        with patch.object(batch, "_load_state", return_value=state), patch.object(batch, "_validate_integrity"):
            with self.assertRaisesRegex(batch.BatchError, "final consumer readback"):
                batch.cmd_next(argparse.Namespace(state=str(self.path.parent / "state.json")))
            task["postcheck_observation"] = {"observed_scope": intent["scope"], "observed_result_ref": "ui://saved",
                                            "observed_values": [["282367.75"]]}
            with self.assertRaisesRegex(batch.BatchError, "canonical"):
                batch.cmd_next(argparse.Namespace(state=str(self.path.parent / "state.json")))


if __name__ == "__main__":
    unittest.main()
