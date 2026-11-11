"""Failure injection tests exercise actual dispatch code, not configuration text."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
from pathlib import Path

import test_weekly_batch as fixtures
from run_weekly_batch import BatchError, _load_state, _validate_integrity
from weekly_execution_runtime import Runtime, RuntimeError_


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.WeeklyBatchTests()
        self.fixture.setUp()
        f = self.fixture
        tasks = f.full_tasks()
        f.plan([tasks[0], tasks[2], tasks[1]])
        f.cli("init", "--plan", f.plan_path, "--state", f.state)
        copy_scope = tasks[0]["intent"]["scope"]
        pre = {"task_key": "copy", "observed_scope": copy_scope, "rich_feishu_record": True,
               "source_heading_start": "heading://source", "right_boundary_exclusion": True,
               "observed_toc_prefix": ["8月W4", "8月W3"], "target_heading_count": 0}
        post = {"task_key": "copy", "observed_scope": copy_scope,
                "observed_result_ref": "fixture://copy", "observed_result": {
                    "ref": "fixture://copy", "rich_feishu_record": True, "source_heading_start": "heading://source",
                    "right_boundary_exclusion": True, "content_blocks": [{"type": "table"}]},
                "observed_toc_prefix": ["9月W1", "8月W4", "8月W3"], "target_heading_count": 1,
                "source_unchanged": True, "section_counts": fixtures.SECTION_COUNTS}
        f.cli("begin", "--state", f.state, "--observation", f.obs("copy-pre.json", pre))
        f.cli("record", "--state", f.state, "--observation", f.obs("copy-post.json", post))
        self.packet = {"identity": {"owner": "本人", "report_url": "https://example.invalid/report", "period": "9月W1"},
                       "workflow_authorized": True, "authorization_ref": "fixture://user-full-week", "issues": []}
        self.continuation = f.root / "continuation.json"
        self.save_packet()
        self.time = 1000.0
        self.r = Runtime(f.state, self.continuation, clock=lambda: self.time)
        self.pre = {"task_key": "report_prose", "observed_scope": tasks[2]["intent"]["scope"],
                    "current_text": "本周：旧", "selected_span_text": "旧", "selected_span_start": 3, "selected_span_end": 4}
        self.post = {"task_key": "report_prose", "observed_scope": tasks[2]["intent"]["scope"],
                     "observed_text": "本周：新", "observed_inline_style_runs": [{"start": 0, "end": 4, "bold": False}],
                     "observed_result_ref": "fixture://fresh-real-effect"}

    def tearDown(self):
        self.fixture.tearDown()

    def save_packet(self):
        self.continuation.write_text(json.dumps(self.packet), encoding="utf-8")

    def test_one_shot_dispatch_owns_payload_and_skips_done(self):
        self.assertEqual(self.r.inspect()["status"], "NEXT_TASK")
        token = self.r.begin(self.pre)["ticket"]
        sent = self.r.claim(token)
        self.assertEqual(sent["action"], {"kind": "prose", "payload": "新"})
        with self.assertRaises(RuntimeError_): self.r.claim(token)
        self.r.record(self.post)
        current = self.r.inspect()
        self.assertEqual(current["current"]["task_key"], "report_values")
        self.assertEqual(current["action"]["payload"], "id\tvalue\n001\t100\n")

    def test_old_task_and_wrong_selection_never_dispatch(self):
        for change in ({"task_key": "previous_task"}, {"selected_span_text": "176"},
                       {"observed_scope": {"url": "wrong", "week": "9月W1", "anchor": "report_prose"}},
                       {"replacement_text": "176"}):
            with self.subTest(change=change), self.assertRaises((RuntimeError_, BatchError)):
                self.r.begin({**self.pre, **change})
            self.assertEqual(self.r.inspect()["status"], "NEXT_TASK")

    def test_unbound_task_ticket_does_not_inherit_other_document_binding(self):
        # Synthetic companion-only report binding; all fixture files are temp.
        # An unrelocated task retains its original scope and needs no report tab.
        report_binding = {"epoch": 1, "actor_id": "report-controller", "session_id": "report-session",
                          "tab_id": "report-tab", "document_url": "https://example.invalid/report",
                          "transition_sha256": "a" * 64}
        original_load = self.r.load
        def with_report_binding():
            state = _load_state(self.fixture.state)
            _validate_integrity(state)
            # Keep the synthetic other-document epoch stable across calls;
            # the ordinary loader rightly revokes an unsealed fake epoch.
            rt = json.loads(self.r.path.read_text()) if self.r.path.exists() else original_load()[1]
            self.assertNotIn("runtime_locator", self.r.current(state))
            rt["binding"] = copy.deepcopy(report_binding)
            return state, rt
        with patch.object(self.r, "load", side_effect=with_report_binding):
            token = self.r.begin(self.pre)["ticket"]
            with self.assertRaises(RuntimeError_):
                self.r.claim(token, report_binding)
            self.assertEqual(self.r.claim(token)["status"], "DISPATCH_ONCE")

    def test_source_modified_after_begin_blocks_claim(self):
        token = self.r.begin(self.pre)["ticket"]
        (self.fixture.root / "prose.txt").write_text("changed", encoding="utf-8")
        with self.assertRaises(BatchError): self.r.claim(token)

    def test_failed_queue_cannot_issue_dispatch(self):
        token = self.r.begin(self.pre)["ticket"]
        self.fixture.cli("fail", "--state", self.fixture.state,
                         "--evidence", "fixture://audited-failure", "--reason", "stop")
        with self.assertRaises(RuntimeError_): self.r.claim(token)

    def test_claim_serializes_against_real_queue_failure_command(self):
        token = self.r.begin(self.pre)["ticket"]
        action = self.r.action
        process = None

        def interleaved_action(task):
            nonlocal process
            process = subprocess.Popen([
                sys.executable, str(Path(__file__).with_name("run_weekly_batch.py")),
                "fail", "--state", str(self.fixture.state), "--evidence",
                "fixture://concurrent-failure", "--reason", "concurrent stop"],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            # A real CLI competitor cannot change pending state within claim.
            time.sleep(0.12)
            self.assertIsNone(process.poll())
            self.assertEqual(json.loads(self.fixture.state.read_text())["tasks"][1]["status"], "pending")
            return action(task)

        self.r.action = interleaved_action
        try:
            self.assertEqual(self.r.claim(token)["status"], "DISPATCH_ONCE")
        finally:
            if process is not None:
                out, err = process.communicate(timeout=5)
                self.assertEqual(process.returncode, 0, out + err)
        self.assertEqual(json.loads(self.fixture.state.read_text())["tasks"][1]["status"], "failed")
        with self.assertRaises(RuntimeError_): self.r.claim(token)

    def test_late_preflight_is_not_renewed_by_repeated_inspect(self):
        token = self.r.begin(self.pre)["ticket"]
        self.time += 16
        with self.assertRaises(RuntimeError_): self.r.claim(token)
        self.assertEqual(self.r.inspect()["status"], "AUDIT_PENDING")

    def test_timeout_after_actual_write_audits_without_resending(self):
        token = self.r.begin(self.pre)["ticket"]
        self.r.claim(token)
        self.r.incident("readback_timeout", "fixture://tool-timeout")
        # A process restart loses no ticket or pending outcome.
        resumed = Runtime(self.fixture.state, self.continuation, clock=lambda: self.time)
        self.assertEqual(resumed.inspect()["runtime"]["ticket"], token)
        self.assertEqual(resumed.begin(self.pre)["status"], "AUDIT_PENDING")
        with self.assertRaises(RuntimeError_): resumed.record(self.post)
        resumed.audit(token, "fixture://call-ended-and-target-observed", True)
        resumed.record(self.post)
        state = json.loads(self.fixture.state.read_text())
        self.assertEqual(state["tasks"][1]["attempts"], 1)
        self.assertEqual(state["tasks"][1]["status"], "done")

    def test_real_clock_120_300_gates_block_progress_not_just_config(self):
        self.r.inspect()
        self.time += 120
        self.assertEqual(self.r.begin(self.pre)["status"], "DIAGNOSE")
        self.r.incident("CDP deadline", "fixture://deadline1")
        self.time += 200
        self.r.incident("another wording same problem", "fixture://deadline2")
        self.time += 100
        self.assertEqual(self.r.begin(self.pre)["status"], "STOP_NO_PROGRESS")
        self.r.diagnostic("fixture://fresh-frontend-state", "same original tab now readable; target unchanged")
        self.assertEqual(self.r.inspect()["status"], "NEXT_TASK")
        with self.assertRaises(RuntimeError_):
            self.r.diagnostic("fixture://fresh-frontend-state", "same observation again")

    def test_fresh_preflight_can_cross_stage_boundary_without_renewing_progress(self):
        self.r.inspect()
        self.time += 118.9
        token = self.r.begin(self.pre)["ticket"]
        self.time += 1.7
        self.assertEqual(self.r.claim(token)["status"], "DISPATCH_ONCE")
        runtime = json.loads(self.r.path.read_text())
        self.assertEqual(runtime["last_progress_at"], 1000.0)
        self.assertEqual(self.r.begin(self.pre)["status"], "AUDIT_PENDING")
        self.r.record(self.post)
        self.assertEqual(self.r.inspect()["status"], "NEXT_TASK")

    def test_stage_boundary_does_not_grandfather_old_ticket_without_checkpoint(self):
        self.r.inspect()
        self.time += 119
        token = self.r.begin(self.pre)["ticket"]
        runtime = json.loads(self.r.path.read_text())
        runtime["tickets"][token].pop("stage_gate_checkpoint")
        self.r.path.write_text(json.dumps(runtime), encoding="utf-8")
        self.time += 2
        self.assertEqual(self.r.claim(token)["status"], "DIAGNOSE")

    def test_stage_boundary_still_blocks_expired_preflight_and_new_incident(self):
        self.r.inspect()
        self.time += 119
        token = self.r.begin(self.pre)["ticket"]
        self.time += 16
        self.assertEqual(self.r.claim(token)["status"], "DIAGNOSE")
        self.time -= 14
        self.r.incident("new failure before send", "fixture://new-incident")
        self.assertEqual(self.r.claim(token)["status"], "DIAGNOSE")
        self.time += 301
        self.assertEqual(self.r.claim(token)["status"], "STOP_NO_PROGRESS")

    def test_stage_boundary_still_rechecks_source_and_permission(self):
        self.r.inspect()
        self.time += 119
        token = self.r.begin(self.pre)["ticket"]
        self.time += 2
        self.packet["workflow_authorized"] = False
        self.save_packet()
        self.assertNotEqual(self.r.claim(token)["status"], "DISPATCH_ONCE")
        self.packet["workflow_authorized"] = True
        self.save_packet()
        (self.fixture.root / "prose.txt").write_text("changed", encoding="utf-8")
        with self.assertRaises(BatchError):
            self.r.claim(token)

    def test_clock_rollback_after_prepare_cannot_make_ticket_fresh(self):
        self.r.inspect()
        self.time += 10
        token = self.r.begin(self.pre)["ticket"]
        self.time -= 1
        with self.assertRaises(RuntimeError_):
            self.r.claim(token)

    def test_pending_timeout_never_authorizes_another_write(self):
        token = self.r.begin(self.pre)["ticket"]
        self.r.claim(token)
        self.r.incident("pending write", "fixture://unsettled")
        self.time += 301
        result = self.r.begin(self.pre)
        self.assertEqual(result["status"], "AUDIT_PENDING")
        self.assertEqual(result["runtime"]["timing_status"], "STOP_NO_PROGRESS")
        self.assertEqual(self.r.claim(token)["status"], "STOP_NO_PROGRESS")

    def test_technical_fault_does_not_become_confirmation(self):
        self.packet["issues"] = [{"id": "browser", "kind": "technical_fault"}]
        self.save_packet()
        self.assertEqual(self.r.begin(self.pre)["status"], "INTERNAL_REVIEW")
        self.assertEqual(self.r.inspect()["questions"], [])
        with self.assertRaises(RuntimeError_): self.r.question_sent("browser", "fixture://question")

    def test_real_permission_blocks_and_question_is_deduplicated(self):
        self.packet["issues"] = [{"id": "permission", "kind": "platform_permission"}]
        self.save_packet()
        self.assertEqual(self.r.begin(self.pre)["status"], "NEEDS_USER_ACTION")
        self.assertEqual(len(self.r.inspect()["questions"]), 1)
        self.r.question_sent("permission", "fixture://actual-user-question")
        self.assertEqual(self.r.inspect()["questions"], [])
        with self.assertRaises(RuntimeError_): self.r.question_sent("permission", "fixture://duplicate")
        # No setting is toggled and no permission is fabricated by this runtime.
        self.assertEqual(self.r.begin(self.pre)["status"], "NEEDS_USER_ACTION")

    def test_generic_yes_does_not_turn_plan_into_actual_fact(self):
        self.packet["issues"] = [{"id": "actual", "kind": "actual_fact", "resolution": {
            "source": "standing_user_rule", "scope": self.packet["identity"],
            "evidence_ref": "fixture://generic-yes", "value": 2800, "basis": "observed_fact"}}]
        self.save_packet()
        with self.assertRaises(ValueError): self.r.begin(self.pre)

    def test_unresolved_fact_is_internal_lookup_before_user_question(self):
        self.packet["issues"] = [{"id": "latest-list", "kind": "actual_fact"}]
        self.save_packet()
        self.assertEqual(self.r.inspect()["status"], "INTERNAL_REVIEW")
        self.packet["issues"][0]["bounded_lookup_exhausted"] = True
        self.save_packet()
        self.assertEqual(self.r.inspect()["status"], "NEEDS_USER_ACTION")

    def test_wrong_period_or_retrograde_clock_fail_closed(self):
        self.r.inspect()
        self.time -= 1
        self.assertEqual(self.r.begin(self.pre)["status"], "CLOCK_ERROR")
        self.packet["identity"]["period"] = "8月W4"
        self.save_packet()
        with self.assertRaises(RuntimeError_): self.r.inspect()

    def test_current_sheet_only_request_cannot_resume_full_week_queue(self):
        self.continuation.write_text(json.dumps({"mode":"sheet_update",
            "continuation":self.packet}), encoding="utf-8")
        with self.assertRaises(RuntimeError_): self.r.begin(self.pre)
        self.assertEqual(json.loads(self.fixture.state.read_text())["tasks"][1]["attempts"], 0)


if __name__ == "__main__":
    unittest.main()
