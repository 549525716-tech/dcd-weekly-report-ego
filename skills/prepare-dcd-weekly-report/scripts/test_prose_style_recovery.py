"""Style-only and no-op span-revision contract tests; temporary fixtures only."""
from __future__ import annotations

import copy
import json
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

import test_weekly_batch as fixtures
from run_weekly_batch import BatchError, effective_runtime_intent
from weekly_execution_runtime import Runtime, RuntimeError_


class ProseRevisionTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.WeeklyBatchTests(methodName="runTest")
        self.fx.setUp()
        tasks = self.fx.full_tasks()
        self.task = tasks[2]
        self.intent = self.task["intent"]
        self.text, self.start, self.end = "Label: body.", 7, 12
        self.styles = [{"start": 0, "end": 7, "bold": True},
                       {"start": 7, "end": 12, "bold": False}]
        self.wrong_styles = [{"start": 0, "end": 12, "bold": True}]
        self.intent.update(expected_old_text=self.text, expected_text=self.text,
                           expected_selected_span="body.", replacement_text="body.",
                           selected_span_text="body.", selected_span_start=7, selected_span_end=12,
                           expected_selection_offsets={"start": 7, "end": 12},
                           expected_inline_style_runs=self.styles)
        self.fx.plan([tasks[0], self.task])
        self.fx.cli("init", "--plan", self.fx.plan_path, "--state", self.fx.state)
        scope = tasks[0]["intent"]["scope"]
        self.obs_cli("begin", {
            "task_key": "copy", "observed_scope": scope, "rich_feishu_record": True,
            "source_heading_start": "heading://source", "right_boundary_exclusion": True,
            "observed_toc_prefix": ["8月W4", "8月W3"], "target_heading_count": 0})
        self.obs_cli("record", {
            "task_key": "copy", "observed_scope": scope, "observed_result_ref": "ui://copy",
            "observed_result": {"rich_feishu_record": True, "source_heading_start": "heading://source",
                                "right_boundary_exclusion": True, "content_blocks": [{"type": "table"}]},
            "observed_toc_prefix": ["9月W1", "8月W4", "8月W3"], "target_heading_count": 1,
            "source_unchanged": True, "section_counts": fixtures.SECTION_COUNTS})
        self.plan_bytes = self.fx.plan_path.read_bytes()
        self.original = copy.deepcopy(self.state()["tasks"][1]["intent"])
        packet = {"identity": {"owner": "本人", "report_url": "https://example.invalid/report", "period": "9月W1"},
                  "workflow_authorized": True, "authorization_ref": "fixture://user", "issues": []}
        path = self.fx.obs("request.json", packet)
        self.r = Runtime(self.fx.state, path, clock=lambda: 1000)

    def tearDown(self):
        self.fx.tearDown()

    def state(self):
        return json.loads(self.fx.state.read_text())

    def obs_cli(self, command, obs, expect=0):
        return self.fx.cli(command, "--state", self.fx.state,
                           "--observation", self.fx.obs("observation.json", obs), expect=expect)

    def approve(self, review, command="style-repair", expect=0):
        return self.fx.cli(command, "--state", self.fx.state,
                           "--review", self.fx.obs("review.json", review), expect=expect)

    def pre(self, *, refined=False, wrong=False):
        start = 8 if refined else 7
        return {"task_key": self.task["task_key"], "observed_scope": self.intent["scope"],
                "current_text": self.text, "selected_span_text": self.text[start:12],
                "selected_span_start": start, "selected_span_end": 12,
                "observed_inline_style_runs": self.wrong_styles if wrong else self.styles,
                "observed_result_ref": "ui://fresh-exact-selection"}

    def post(self, *, wrong=False):
        return {"task_key": self.task["task_key"], "observed_scope": self.intent["scope"],
                "observed_text": self.text, "observed_inline_style_runs": self.wrong_styles if wrong else self.styles,
                "observed_result_ref": "ui://wrong-style" if wrong else "ui://final-style"}

    def fail_style(self):
        pre = self.pre()
        del pre["observed_inline_style_runs"], pre["observed_result_ref"]
        ticket = self.r.begin(pre)["ticket"]
        self.r.claim(ticket)
        with self.assertRaises(RuntimeError_):
            self.r.record(self.post(wrong=True))
        self.r.audit(ticket, "audit://settled-first-value-send", True)
        return {"schema": "weekly-prose-style-repair.v1", "task_key": self.task["task_key"],
                "cause_changed": "Exact final text; inherited bold; one formatting-only toggle",
                "decision_ref": "review://independent-style-only", "audit_ref": "audit://settled-first-value-send",
                "failed_route_key": self.task["route_key"], "failure_evidence": "ui://wrong-style",
                "safe_state_ref": "ui://fresh-selection", "write_call_settled": True, "write_outcome_audited": True,
                "safe_prose_observation": self.pre(wrong=True)}

    def refinement(self):
        return {"schema": "weekly-prose-span-refinement.v1", "task_key": self.task["task_key"],
                "cause_changed": "Keep first original nonbold character before same-value send",
                "decision_ref": "review://independent-refinement", "audit_ref": "audit://original-style",
                "safe_state_ref": "ui://fresh-selection", "original_span": {"start": 7, "end": 12, "text": "body."},
                "refined_span": {"start": 8, "end": 12, "text": "ody."},
                "safe_prose_observation": self.pre(refined=True)}

    def test_style_repair_dispatch_is_format_only_once_and_preserves_original_contract(self):
        review = self.fail_style()
        failure = copy.deepcopy(self.state()["tasks"][1]["failure_history"])
        self.assertEqual(self.approve(review)["status"], "STYLE_REPAIR_APPROVED")
        before = self.state()["tasks"][1]
        self.assertEqual(before["attempts"], 1)
        token = self.r.begin(self.pre(wrong=True))["ticket"]
        action = self.r.claim(token)["action"]
        self.assertEqual(action, {"kind": "prose_style", "key": "Meta+b", "attribute": "bold", "from": True, "to": False})
        with self.assertRaises(RuntimeError_):
            self.r.claim(token)
        self.r.record(self.post())
        after = self.state()["tasks"][1]
        self.assertEqual((after["attempts"], after["recovery_count"], after["status"]), (2, 1, "done"))
        self.assertEqual(after["intent"], self.original)
        self.assertEqual(after["failure_history"], failure)
        self.assertEqual(self.fx.plan_path.read_bytes(), self.plan_bytes)
        events = json.loads(self.r.path.read_text())["events"]
        self.assertEqual([e["action_kind"] for e in events if e["kind"] == "dispatched"], ["prose", "prose_style"])
        self.assertEqual(events[-1]["action_kind"], "prose_style")
        self.approve(review, expect=2)

    def test_style_review_rejects_changed_text_scope_styles_or_selection_without_mutation(self):
        review = self.fail_style()
        before = self.state()
        mutations = [
            {"current_text": "Label: different"}, {"selected_span_start": 8},
            {"selected_span_text": "ody."}, {"observed_scope": dict(self.intent["scope"], anchor="new-zone")},
            {"observed_inline_style_runs": self.styles}, {"observed_inline_style_runs": []},
            {"observed_inline_style_runs": [{"start": 0, "end": 7, "bold": False}, {"start": 7, "end": 12, "bold": True}]},
            {"observed_inline_style_runs": [{"start": 0, "end": 12, "bold": True, "italic": True}]},
            {"observed_result_ref": "clipboard://not-evidence"}]
        for mutation in mutations:
            bad = copy.deepcopy(review)
            bad["safe_prose_observation"].update(mutation)
            with self.subTest(mutation=mutation):
                self.approve(bad, expect=2)
                self.assertEqual(self.state(), before)
        for key in ("write_call_settled", "write_outcome_audited"):
            self.approve(dict(review, **{key: False}), expect=2)

    def test_style_fresh_preflight_and_final_style_remain_mandatory(self):
        review = self.fail_style()
        self.approve(review)
        before = self.state()
        with self.assertRaises((BatchError, RuntimeError_)):
            self.r.begin(self.pre())  # already-correct style cannot be toggled again
        self.assertEqual(self.state(), before)
        token = self.r.begin(self.pre(wrong=True))["ticket"]
        self.r.claim(token)
        with self.assertRaises(RuntimeError_):
            self.r.record(self.post(wrong=True))
        review["failure_evidence"] = self.state()["tasks"][1]["failure"]["evidence"]
        self.approve(review, expect=2)  # shared one-recovery cap

    def test_refinement_sends_only_internal_same_value_span_and_seals_both_spans(self):
        review = self.refinement()
        result = self.approve(review, command="span-refinement")
        self.assertEqual(result["status"], "SPAN_REFINEMENT_APPROVED")
        task = self.state()["tasks"][1]
        self.assertEqual(task["attempts"], 0)
        self.assertEqual(task["span_refinement"]["review"], review)
        runtime = effective_runtime_intent(task)
        self.assertEqual(runtime["expected_selection_offsets"], {"start": 8, "end": 12})
        self.assertEqual(runtime["replacement_text"], "ody.")
        self.assertEqual(effective_runtime_intent(task, "postcheck"), self.original)
        self.approve(review, command="span-refinement", expect=2)
        token = self.r.begin(self.pre(refined=True))["ticket"]
        self.assertEqual(self.r.claim(token)["action"], {"kind": "prose", "payload": "ody."})
        self.r.record(self.post())
        self.assertEqual(self.state()["tasks"][1]["intent"], self.original)
        self.assertEqual(self.fx.plan_path.read_bytes(), self.plan_bytes)

    def test_refinement_rejects_nonexact_boundary_wrong_identity_and_changed_style(self):
        review = self.refinement()
        before = self.state()
        bads = [dict(review, task_key="later-task"),
                dict(review, refined_span={"start": 9, "end": 12, "text": "dy."}),
                dict(review, original_span={"start": 6, "end": 12, "text": " body."})]
        for mutation in ({"selected_span_start": 7}, {"current_text": "Label: edit."},
                         {"observed_inline_style_runs": self.wrong_styles}):
            bad = copy.deepcopy(review)
            bad["safe_prose_observation"].update(mutation)
            bads.append(bad)
        for bad in bads:
            self.approve(bad, command="span-refinement", expect=2)
            self.assertEqual(self.state(), before)
        self.fail_style()
        self.approve(review, command="span-refinement", expect=2)

    def test_no_style_action_can_be_smuggled_into_an_original_intent(self):
        task = copy.deepcopy(self.state()["tasks"][1])
        task["intent"]["prose_style_action"] = {"key": "Meta+b", "attribute": "bold", "from": True, "to": False}
        with self.assertRaises(RuntimeError_):
            self.r.action(task)

    def test_installed_js_python_bridge_executes_only_the_sealed_format_action(self):
        self.r.clock = time.time
        self.approve(self.fail_style())
        config = {"state": str(self.fx.state), "continuation": str(self.r.continuation_path),
                  "python": sys.executable, "before": self.pre(wrong=True), "after": self.post()}
        path = self.fx.obs("bridge-config.json", config)
        node = shutil.which("node")
        self.assertIsNotNone(node)
        result = subprocess.run([node, str(Path(__file__).with_name("test_prose_revision_bridge.mjs")), str(path)],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["format_writes"], 1)
        self.assertEqual(self.state()["tasks"][1]["status"], "done")


if __name__ == "__main__":
    unittest.main()
