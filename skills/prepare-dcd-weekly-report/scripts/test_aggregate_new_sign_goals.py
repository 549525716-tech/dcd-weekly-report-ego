#!/usr/bin/env python3
"""Contract regression for sourced new-sign goals without invented merchant IDs."""
import copy
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from check_write_intent import check
from run_weekly_batch import _validate_canonical_consumers, _validate_task_list
from test_weekly_business_contract import fixture
from weekly_business_contract import build_action_plan, validate_action_plan, validate_business_manifest


class AggregateNewSignGoalTests(unittest.TestCase):
    def inputs(self, *, owner="o", cutoff="2026-10-30"):
        candidates = [
            {"owner": owner, "cutoff": cutoff, "source_ref": f"fixture://known/{i}",
             "merchant_id": str(1000 + i), "action": action, "quantity": quantity}
            for i, (action, quantity) in enumerate(
                [("recovery", 10)] * 13 + [("recovery", 11)]
                + [("existing_stock_growth", q) for q in (5, 5, 10, 10)], 1)
        ]
        candidates[0]["promotion_amount"] = 5600
        return dict(owner=owner, cutoff=cutoff, candidates=candidates, exclusions=[])

    def goal(self, *, owner="o", cutoff="2026-10-30"):
        return {"goal_id": "aggregate-new-sign:template-cold-visits", "owner": owner,
                "cutoff": cutoff, "action": "new_sign", "count": 2, "quantity": 20,
                "source_ref": "fixture://observed-template#new-sign-target"}

    def test_preserved_goal_reconciles_141_plus_30_plus_20_without_fake_merchant(self):
        args, goal = self.inputs(), self.goal()
        before = copy.deepcopy((args, goal))
        plan = build_action_plan(**args, aggregate_new_sign_goals=[goal])
        self.assertEqual(plan["totals"], {"existing_stock_growth": 30, "new_sign": 20,
                         "recovery": 141, "total": 191, "promotion_total": "5600", "merchant_count": 18})
        self.assertEqual(len(plan["entries"]), 18)
        self.assertNotIn("merchant_id", plan["aggregate_new_sign_goals"][0])
        self.assertEqual(plan["aggregate_new_sign_goals"][0]["count"], 2)
        self.assertEqual(validate_action_plan(plan), plan)
        self.assertEqual((args, goal), before)

    def test_no_aggregate_output_is_exactly_backward_compatible(self):
        args = self.inputs()
        entries = copy.deepcopy(args["candidates"])
        entries[0]["promotion_amount"] = "5600"
        expected = {"schema": "weekly-action-plan.v1", **copy.deepcopy(args),
                    "quantity_overrides": [], "entries": entries,
                    "totals": {"existing_stock_growth": 30, "new_sign": 0, "recovery": 141,
                               "total": 171, "promotion_total": "5600", "merchant_count": 18},
                    "evidence_status": "resolved_plan_not_actual_or_commitment"}
        for kwargs in ({}, {"aggregate_new_sign_goals": None}, {"aggregate_new_sign_goals": []}):
            plan = build_action_plan(**args, **kwargs)
            self.assertEqual(plan, expected)
            self.assertEqual(json.dumps(plan), json.dumps(expected))
            validate_action_plan(plan)

    def test_merchant_exclusion_override_and_identified_new_sign_still_apply(self):
        args = self.inputs()
        args["candidates"].append(dict(args["candidates"][0], merchant_id="2000", action="new_sign", quantity=7))
        args["exclusions"] = [{"owner": "o", "cutoff": args["cutoff"], "merchant_id": "1001", "authorization_ref": "fixture://remove"}]
        args["quantity_overrides"] = [{"owner": "o", "cutoff": args["cutoff"], "merchant_id": "1002", "quantity": 3, "authorization_ref": "fixture://override"}]
        plan = build_action_plan(**args, aggregate_new_sign_goals=[self.goal()])
        self.assertEqual(plan["totals"]["new_sign"], 27)
        self.assertEqual(plan["totals"]["recovery"], 124)
        self.assertEqual(plan["totals"]["total"], 181)
        self.assertNotIn("1001", [row["merchant_id"] for row in plan["entries"]])
        validate_action_plan(plan)

    def test_duplicate_goal_id_source_alias_and_merchant_collision_are_rejected(self):
        goal = self.goal()
        for second in (dict(goal), dict(goal, source_ref="fixture://different-source"),
                       dict(goal, goal_id="aggregate-new-sign:renamed"),
                       dict(goal, goal_id="aggregate-new-sign:renamed", source_ref=" " + goal["source_ref"] + " ")):
            with self.subTest(second=second), self.assertRaisesRegex(ValueError, "duplicate aggregate"):
                build_action_plan(**self.inputs(), aggregate_new_sign_goals=[goal, second])
        args = self.inputs()
        args["candidates"][0]["merchant_id"] = goal["goal_id"]
        with self.assertRaisesRegex(ValueError, "collision"):
            build_action_plan(**args, aggregate_new_sign_goals=[goal])

    def test_only_new_sign_with_exact_owner_cutoff_and_nonempty_source(self):
        for change in ({"action": "recovery"}, {"action": "existing_stock_growth"},
                       {"owner": "other"}, {"cutoff": "2026-10-23"},
                       {"source_ref": " "}, {"source_ref": None},
                       {"goal_id": "1001"}, {"goal_id": "aggregate-new-sign:"},
                       {"goal_id": " aggregate-new-sign:x"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                build_action_plan(**self.inputs(), aggregate_new_sign_goals=[dict(self.goal(), **change)])

    def test_merchant_and_monetary_fields_are_forbidden_even_when_null_or_zero(self):
        for key in ("merchant_id", "promotion_amount", "amount", "merchant_ids"):
            for value in (None, 0, "1001"):
                with self.subTest(key=key, value=value), self.assertRaisesRegex(ValueError, "forbidden"):
                    build_action_plan(**self.inputs(), aggregate_new_sign_goals=[dict(self.goal(), **{key: value})])

    def test_numeric_values_reject_missing_bool_fraction_negative_and_nonfinite(self):
        for field in ("count", "quantity"):
            values = [None, "", True, False, -1, 1.5, "NaN", "Infinity", "-Infinity"]
            if field == "count":
                values.append(0)
            for value in values:
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    build_action_plan(**self.inputs(), aggregate_new_sign_goals=[dict(self.goal(), **{field: value})])
        plan = build_action_plan(**self.inputs(), aggregate_new_sign_goals=[dict(self.goal(), count="2", quantity="20")])
        self.assertEqual(plan["aggregate_new_sign_goals"][0]["count"], 2)
        self.assertEqual(plan["aggregate_new_sign_goals"][0]["quantity"], 20)
        validate_action_plan(plan)

    def test_malformed_lists_rows_and_missing_fields_fail_closed(self):
        for goals in ({}, "", 0, (), [None], [[]], [{}]):
            with self.subTest(goals=goals), self.assertRaises(ValueError):
                build_action_plan(**self.inputs(), aggregate_new_sign_goals=goals)
        for key in self.goal():
            goal = self.goal()
            del goal[key]
            with self.subTest(key=key), self.assertRaises(ValueError):
                build_action_plan(**self.inputs(), aggregate_new_sign_goals=[goal])

    def test_validation_rebuild_rejects_tampered_totals_entries_and_goal_quantity(self):
        plan = build_action_plan(**self.inputs(), aggregate_new_sign_goals=[self.goal()])
        changes = [lambda p: p["totals"].update(total=171), lambda p: p["totals"].update(new_sign=0),
                   lambda p: p["totals"].update(merchant_count=20),
                   lambda p: p["entries"].append(dict(p["entries"][0], merchant_id="fake")),
                   lambda p: p["aggregate_new_sign_goals"][0].update(quantity=21),
                   lambda p: p.pop("aggregate_new_sign_goals")]
        for change in changes:
            tampered = copy.deepcopy(plan)
            change(tampered)
            with self.assertRaises(ValueError):
                validate_action_plan(tampered)

    def test_existing_manifest_batch_write_and_readback_gates_accept_rebuilt_191(self):
        doc, daily, daily_observed = fixture()
        contract = doc["weekly_business_contract"]
        plan = build_action_plan(**self.inputs(owner=contract["owner"], cutoff=contract["cutoff"]),
                                 aggregate_new_sign_goals=[self.goal(owner=contract["owner"], cutoff=contract["cutoff"])])
        contract["required_fields"].append("action_plan")
        contract["action_plan"] = plan
        values = ["30", "20", "141", "191"]
        doc["tables"]["action"] = {"values_tsv": "\t".join(values) + "\n"}
        for col, metric in enumerate(("existing_stock_growth", "new_sign", "recovery", "total")):
            contract["slots"].append({"slot_id": "action_" + metric, "metric": "action_plan." + metric,
                                     "action": "write", "task_key": "action", "recipe_id": "sheet_values_v1",
                                     "scope": daily["scope"], "target_range": "A8:D8", "payload_pointer": "/tables/action",
                                     "binding": {"cell": [0, col], "precision": 0}})
        action = dict(daily, task_key="action", target_range="A8:D8", payload_pointer="/tables/action")
        action_observed = {"task_key": "action", "observed_scope": daily["scope"],
                           "observed_result_ref": "fixture://saved-action", "observed_values": [values]}
        observations = {"daily": daily_observed, "action": action_observed}
        validate_business_manifest(doc, tasks=[daily, action], observations=observations)
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.json"
            source.write_text(json.dumps(doc))
            tasks = []
            for intent in (daily, action):
                intent.update(source_file=str(source), expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
                task = {"task_key": intent["task_key"], "stage": "author", "route_key": "browser/values",
                        "intent": intent, "postcheck_observation": observations[intent["task_key"]]}
                tasks.append(task)
                text = doc["tables"][intent["task_key"]]["values_tsv"]
                self.assertEqual(check(dict(intent, phase="preflight", observed_scope=intent["scope"],
                                            blocked_recipes=[], clipboard_text=text)), [])
            _validate_task_list({"run_id": "aggregate-test", "required_task_keys": ["daily", "action"], "tasks": tasks}, Path(tmp) / "plan.json")
            _validate_canonical_consumers(tasks, final=True)
        action_observed["observed_values"][0][3] = "171"
        with self.assertRaises(ValueError):
            validate_business_manifest(doc, tasks=[daily, action], observations=observations)


if __name__ == "__main__":
    unittest.main()
