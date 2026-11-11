#!/usr/bin/env python3
"""Offline regressions for direct damaged-span repair; no browser or live state."""
from __future__ import annotations

import copy
import json
import unittest

from run_weekly_batch import BatchError, effective_runtime_intent
import test_weekly_batch as batch_fixtures


class BoundedRepairTests(unittest.TestCase):
    def setUp(self):
        self.fx = batch_fixtures.WeeklyBatchTests(methodName="runTest")
        self.fx.setUp()
        tasks = self.fx.full_tasks()
        self.tasks = [tasks[0], tasks[2]]
        self.key = self.tasks[1]["task_key"]
        self.prefix = "1、按报表口径，回捞及新签"
        self.suffix = "台"
        self.old_span = "1家，车源增长1"
        self.replacement = "3家，车源增长6"
        self.old = self.prefix + self.old_span + self.suffix
        self.final = self.prefix + self.replacement + self.suffix
        self.damaged = self.prefix + "176" + self.suffix
        self.intent = self.tasks[1]["intent"]
        self.intent.update(
            expected_old_text=self.old, expected_selected_span=self.old_span,
            selected_span_text=self.old_span, selected_span_start=len(self.prefix),
            selected_span_end=len(self.prefix) + len(self.old_span),
            replacement_text=self.replacement, expected_text=self.final,
            expected_inline_style_runs=self.styles(self.final),
        )
        self.fx.plan(self.tasks)
        self.fx.cli("init", "--plan", self.fx.plan_path, "--state", self.fx.state)
        scope = self.tasks[0]["intent"]["scope"]
        self.cli_obs("begin", "copy-pre", {
            "task_key": "copy", "observed_scope": scope,
            "rich_feishu_record": True, "source_heading_start": "heading://source",
            "right_boundary_exclusion": True,
            "observed_toc_prefix": ["8月W4", "8月W3"], "target_heading_count": 0,
        })
        self.cli_obs("record", "copy-post", {
            "task_key": "copy", "observed_scope": scope,
            "observed_result_ref": "ui://copy",
            "observed_result": {"rich_feishu_record": True,
                                "source_heading_start": "heading://source",
                                "right_boundary_exclusion": True,
                                "content_blocks": [{"type": "paragraph"}]},
            "observed_toc_prefix": ["9月W1", "8月W4", "8月W3"],
            "target_heading_count": 1, "source_unchanged": True,
            "section_counts": batch_fixtures.SECTION_COUNTS,
        })
        self.original_pre = {
            "task_key": self.key, "observed_scope": self.intent["scope"],
            "current_text": self.old, "selected_span_text": self.old_span,
            "selected_span_start": len(self.prefix),
            "selected_span_end": len(self.prefix) + len(self.old_span),
        }
        self.cli_obs("begin", "original-pre", self.original_pre)
        self.cli_obs("record", "wrong-post", self.post(self.damaged), expect=2)
        self.before = self.state()
        self.plan_bytes = self.fx.plan_path.read_bytes()
        self.review = {
            "schema": "weekly-prose-bounded-repair.v1", "task_key": self.key,
            "cause_changed": "Remove stale task closure; dispatch explicit sealed payload",
            "decision_ref": "review://independent-fault-review",
            "audit_ref": "audit://settled-wrong-inline-write",
            "failed_route_key": self.tasks[1]["route_key"],
            "failure_evidence": "ui://actual-prose",
            "safe_state_ref": "ui://current-native-block",
            "write_call_settled": True, "write_outcome_audited": True,
            "safe_prose_observation": self.repair_pre(),
        }

    def tearDown(self):
        self.fx.tearDown()

    def styles(self, text):
        return [{"start": 0, "end": 2, "bold": True},
                {"start": 2, "end": len(text), "bold": False}]

    def state(self):
        return json.loads(self.fx.state.read_text(encoding="utf-8"))

    def cli_obs(self, command, name, obs, expect=0):
        path = self.fx.obs(name + ".json", copy.deepcopy(obs))
        return self.fx.cli(command, "--state", self.fx.state,
                           "--observation", path, expect=expect)

    def approve(self, review=None, expect=0, command="bounded-repair"):
        path = self.fx.obs("repair-review.json", copy.deepcopy(review or self.review))
        return self.fx.cli(command, "--state", self.fx.state, "--review", path, expect=expect)

    def post(self, text):
        return {"task_key": self.key, "observed_scope": self.intent["scope"],
                "observed_text": text, "observed_inline_style_runs": self.styles(text),
                "observed_result_ref": "ui://actual-prose"}

    def repair_pre(self):
        return {"task_key": self.key, "observed_scope": self.intent["scope"],
                "current_text": self.damaged, "selected_span_text": "176",
                "selected_span_start": len(self.prefix),
                "selected_span_end": len(self.prefix) + 3,
                "observed_inline_style_runs": self.styles(self.damaged),
                "observed_result_ref": "ui://fresh-audited-preimage"}

    def test_direct_correction_keeps_original_plan_and_failure_history(self):
        approved = self.approve()
        self.assertEqual(approved["status"], "BOUNDED_REPAIR_APPROVED")
        self.assertEqual(approved["current"]["intent"], self.before["tasks"][1]["intent"])
        self.assertEqual(approved["current"]["runtime_intent"]["expected_old_text"], self.damaged)
        state = self.state()
        task = state["tasks"][1]
        self.assertEqual(task["status"], "outstanding")
        self.assertEqual(task["attempts"], 1)  # approval is not a write
        self.assertEqual(task["failure_history"], self.before["tasks"][1]["failure_history"])
        self.assertEqual(task["attempt_history"][0]["preflight_observation"], self.original_pre)
        self.assertEqual(task["attempt_history"][0]["postcheck_observation"], self.post(self.damaged))
        self.assertEqual(state["tasks"][0], self.before["tasks"][0])
        self.assertEqual(self.fx.plan_path.read_bytes(), self.plan_bytes)
        runtime = effective_runtime_intent(task)
        runtime["scope"]["anchor"] = "mutated caller copy"
        self.assertEqual(task["intent"]["scope"], self.intent["scope"])
        self.assertEqual(effective_runtime_intent(task, "postcheck"), task["intent"])
        pre = self.repair_pre()
        pre["observed_result_ref"] = "ui://new-preflight-after-review"
        self.assertEqual(self.cli_obs("begin", "repair-pre", pre)["status"], "PENDING_UI_WRITE")
        self.assertEqual(self.cli_obs("record", "final-post", self.post(self.final))["status"], "DONE")
        after = self.state()
        self.assertEqual(after["tasks"][1]["attempts"], 2)
        self.assertEqual(after["tasks"][1]["recovery_count"], 1)
        self.assertEqual(after["tasks"][1]["intent"], self.before["tasks"][1]["intent"])
        self.assertEqual(after["tasks"][1]["failure_history"], self.before["tasks"][1]["failure_history"])
        self.assertEqual(self.fx.cli("next", "--state", self.fx.state)["status"], "READY_FOR_FINAL_QA")
        self.assertTrue(after["not_verified"])
        self.approve(expect=2)  # no rewind of a done task

    def test_review_requires_exact_evidence_fields_and_settled_latest_failure(self):
        for key in self.review:
            bad = copy.deepcopy(self.review)
            del bad[key]
            with self.subTest(missing=key):
                self.approve(bad, expect=2)
        for key in ("cause_changed", "decision_ref", "audit_ref", "safe_state_ref"):
            bad = copy.deepcopy(self.review)
            bad[key] = " "
            with self.subTest(blank=key):
                self.approve(bad, expect=2)
        for key, value in (("write_call_settled", False), ("write_outcome_audited", 1),
                           ("failure_evidence", "ui://old-failure"),
                           ("task_key", "adjacent"), ("failed_route_key", "route-alias"),
                           ("schema", "weekly-batch.v1"), ("replacement_text", "999")):
            bad = copy.deepcopy(self.review)
            bad[key] = value
            with self.subTest(changed=key):
                self.approve(bad, expect=2)
        self.assertEqual(self.state(), self.before)

    def test_reject_scope_source_whole_paragraph_and_neighbor_edit(self):
        mutations = [
            {"observed_scope": dict(self.intent["scope"], anchor="neighbor")},
            {"observed_scope": dict(self.intent["scope"], week="history")},
            {"task_key": "another-task"}, {"source_file": "other.json"},
            {"observed_result_ref": "clipboard://input"},
            {"observed_result_ref": ""},
            {"current_text": "改" + self.damaged[1:]},
            {"current_text": self.damaged + "用户新备注"},
            {"selected_span_start": True},
            {"selected_span_start": len(self.prefix) - 1},
            {"selected_span_end": len(self.prefix) + 4},
            {"selected_span_text": self.damaged, "selected_span_start": 0,
             "selected_span_end": len(self.damaged)},
        ]
        for values in mutations:
            bad = copy.deepcopy(self.review)
            bad["safe_prose_observation"].update(values)
            with self.subTest(values=values):
                self.approve(bad, expect=2)
        self.assertEqual(self.state(), self.before)

    def test_reject_missing_partial_overlapping_and_changed_style(self):
        variants = [None, [], [{"start": 0, "end": 2, "bold": True}],
                    [{"start": 0, "end": len(self.damaged)}],
                    [{"start": 0, "end": len(self.damaged), "bold": True}],
                    self.styles(self.damaged) + [{"start": 2, "end": 3, "bold": False}],
                    [{"start": 0, "end": 2, "bold": False},
                     {"start": 2, "end": len(self.damaged), "bold": False}]]
        for styles in variants:
            bad = copy.deepcopy(self.review)
            bad["safe_prose_observation"]["observed_inline_style_runs"] = styles
            with self.subTest(styles=styles):
                self.approve(bad, expect=2)

    def test_changed_preimage_already_original_or_final_does_not_authorize_repair(self):
        for text, span in ((self.old, self.old_span), (self.final, self.replacement)):
            bad = copy.deepcopy(self.review)
            bad["safe_prose_observation"].update(
                current_text=text, selected_span_text=span,
                selected_span_end=len(self.prefix) + len(span),
                observed_inline_style_runs=self.styles(text))
            with self.subTest(text=text):
                self.approve(bad, expect=2)

    def test_fresh_begin_rejects_new_text_span_or_style_without_consuming_write(self):
        self.approve()
        before_begin = self.state()
        variants = [dict(self.repair_pre(), current_text=self.damaged + "新"),
                    dict(self.repair_pre(), selected_span_text="175"),
                    dict(self.repair_pre(), selected_span_end=len(self.prefix) + 2),
                    dict(self.repair_pre(), observed_inline_style_runs=[]),
                    dict(self.repair_pre(), observed_result_ref="clipboard://input"),
                    dict(self.repair_pre(), replacement_text="888")]
        for key in self.repair_pre():
            bad = self.repair_pre()
            del bad[key]
            variants.append(bad)
        for obs in variants:
            with self.subTest(obs=obs):
                self.cli_obs("begin", "reject-new-edit", obs, expect=2)
                self.assertEqual(self.state(), before_begin)
        self.cli_obs("begin", "repair-pre", self.repair_pre())
        self.cli_obs("begin", "duplicate-begin", self.repair_pre(), expect=2)

    def test_final_postcheck_cannot_weaken_original_text_or_style(self):
        self.approve()
        self.cli_obs("begin", "repair-pre", self.repair_pre())
        wrong = self.post(self.final)
        wrong["observed_inline_style_runs"] = [{"start": 0, "end": len(self.final), "bold": True}]
        result = self.cli_obs("record", "wrong-style", wrong, expect=2)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(len(self.state()["tasks"][1]["failure_history"]), 2)
        self.approve(expect=2)
        retry = copy.deepcopy(self.review)
        retry["failure_evidence"] = self.state()["tasks"][1]["failure"]["evidence"]
        self.approve(retry, expect=2, command="recover")
        self.cli_obs("begin", "cannot-replay", self.repair_pre(), expect=2)

    def test_second_failed_write_can_close_only_by_audited_nonwriting_readback(self):
        self.approve()
        self.cli_obs("begin", "repair-pre", self.repair_pre())
        self.fx.cli("fail", "--state", self.fx.state, "--evidence", "ui://timeout",
                    "--reason", "write settled but initial observation missing")
        self.cli_obs("record", "unguarded-readback", self.post(self.final), expect=2)
        final = self.post(self.final)
        final.update(reobservation_of_failure_evidence="ui://timeout", write_call_settled=True,
                     write_outcome_audited=True, reobservation_audit_ref="audit://late-read",
                     additional_write_performed=False)
        self.cli_obs("record", "audited-final", final)
        self.assertEqual(self.state()["tasks"][1]["attempts"], 2)

    def test_regular_recover_and_bounded_repair_share_one_retry_cap(self):
        normal = {key: value for key, value in self.review.items()
                  if key not in {"schema", "safe_prose_observation"}}
        self.approve(normal, command="recover")
        self.cli_obs("begin", "damaged-not-original", self.original_pre | {"current_text": self.damaged}, expect=2)
        self.cli_obs("begin", "restored-original", self.original_pre)
        self.fx.cli("fail", "--state", self.fx.state, "--evidence", "ui://second-failure",
                    "--reason", "synthetic second write failure")
        retry = copy.deepcopy(self.review)
        retry["failure_evidence"] = "ui://second-failure"
        self.approve(retry, expect=2)

    def test_pending_outstanding_and_nonprose_tasks_cannot_use_bounded_repair(self):
        # These are isolated synthetic fixture files, never historical live state.
        for status in ("pending", "outstanding", "done"):
            state = copy.deepcopy(self.before)
            state["tasks"][1]["status"] = status
            self.fx.state.write_text(json.dumps(state), encoding="utf-8")
            with self.subTest(status=status):
                self.approve(expect=2)
        task = copy.deepcopy(self.before["tasks"][1])
        task["intent"]["recipe_id"] = "sheet_values_v1"
        task["bounded_repair"] = {"review": self.review}
        with self.assertRaises(BatchError):
            effective_runtime_intent(task)

    def test_sealed_source_plan_and_review_mutation_fail_closed(self):
        self.approve()
        approved = self.state()
        approved["tasks"][1]["bounded_repair"]["review"]["safe_prose_observation"]["selected_span_text"] = "175"
        self.fx.state.write_text(json.dumps(approved), encoding="utf-8")
        self.fx.cli("next", "--state", self.fx.state, expect=2)
        self.fx.state.write_text(json.dumps(self.before), encoding="utf-8")
        source = self.fx.root / self.intent["source_file"]
        original = source.read_bytes()
        source.write_text("changed", encoding="utf-8")
        self.approve(expect=2)
        source.write_bytes(original)
        self.fx.plan_path.write_bytes(self.plan_bytes + b"\n")
        self.approve(expect=2)


if __name__ == "__main__":
    unittest.main()
