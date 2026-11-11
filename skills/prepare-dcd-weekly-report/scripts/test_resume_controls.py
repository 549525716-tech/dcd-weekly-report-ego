"""Same-run failure isolation and one-version native transport repair tests."""
import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

import run_weekly_batch as batch
import weekly_resume_guards as guards
import test_weekly_batch as fixtures
from weekly_execution_runtime import Runtime, RuntimeError_


class ResumeControlsTests(unittest.TestCase):
    def setUp(self):
        self.f = fixtures.WeeklyBatchTests(); self.f.setUp()
        f = self.f
        tasks = f.full_tasks()[:3]
        tasks[1]["intent"]["target_table_id"] = "sheet-1"
        tasks[1]["intent"]["table_identity_ref"] = "fixture://native-table-identity"
        f.plan(tasks)
        f.cli("init", "--plan", f.plan_path, "--state", f.state)
        scope = tasks[0]["intent"]["scope"]
        pre = {"task_key": "copy", "observed_scope": scope, "rich_feishu_record": True,
               "source_heading_start": "heading://source", "right_boundary_exclusion": True,
               "observed_toc_prefix": ["8月W4", "8月W3"], "target_heading_count": 0}
        post = {"task_key": "copy", "observed_scope": scope, "observed_result_ref": "fixture://copy",
                "observed_result": {"ref": "fixture://copy", "rich_feishu_record": True,
                  "source_heading_start": "heading://source", "right_boundary_exclusion": True,
                  "content_blocks": [{"type": "table"}]},
                "observed_toc_prefix": ["9月W1", "8月W4", "8月W3"], "target_heading_count": 1,
                "source_unchanged": True, "section_counts": fixtures.SECTION_COUNTS}
        f.cli("begin", "--state", f.state, "--observation", f.obs("copy-pre", pre))
        f.cli("record", "--state", f.state, "--observation", f.obs("copy-post", post))
        self.auth = f.source("authorization.json", {
            "schema": "weekly-code-repair-resume-authorization.v1", "run_id": "synthetic-run",
            "owner": "本人", "cutoff": "2026-09-04", "comparison_cutoff": "2026-08-28",
            "target_period": "9月W1", "user_request": "Repair installed sender and resume this same run",
            "authorized": {"repair_installed_sender_and_queue": True, "resume_same_execution_state": True}})
        self.proof = f.source("actual-audit.json", {"actual": "old", "fixture": True})
        self.continuation = f.source("continuation.json", {
            "identity": {"owner": "本人", "report_url": "https://example.invalid/report", "period": "9月W1"},
            "workflow_authorized": True, "authorization_ref": "fixture://user", "issues": []})
        self.r = Runtime(f.state, self.continuation, clock=lambda: 1000)
        self.pre = {"task_key": "report_values", "observed_scope": tasks[1]["intent"]["scope"],
                    "clipboard_text": "id\tvalue\n001\t100\n", "observed_target_table_id": "sheet-1",
                    "observed_table_identity_ref": "fixture://native-table-identity"}

    def tearDown(self):
        self.f.tearDown()

    def state(self):
        return json.loads(self.f.state.read_text())

    def desc(self, path):
        return {"path": str(path), "sha256": guards.file_hash(path)}

    def fail_twice(self):
        f = self.f
        for i in range(2):
            f.cli("begin", "--state", f.state, "--observation", f.obs(f"pre{i}", self.pre))
            f.cli("fail", "--state", f.state, "--evidence", f"fixture://failure-{i}", "--reason", "Paste had no effect")
            if i == 0:
                review = {"task_key": "report_values", "cause_changed": "fresh menu", "decision_ref": "fixture://review",
                    "audit_ref": "fixture://actual", "failed_route_key": "local/report/values",
                    "failure_evidence": "fixture://failure-0", "safe_state_ref": "fixture://unchanged",
                    "write_call_settled": True, "write_outcome_audited": True}
                f.cli("recover", "--state", f.state, "--review", f.obs("recover", review))

    def base_review(self, schema):
        return {"schema": schema, "expected_state_sha256": guards.file_hash(self.f.state),
                "task_digest": guards.task_digest(self.state()), "authorization": self.desc(self.auth),
                "decision_ref": "fixture://independent-reviewed-resume"}

    def dependencies(self):
        state = self.state()
        return dict(self.base_review("weekly-dependency-review.v1"),
            depends_on=guards.required_dependencies(state), failure_audits={"report_values": {
                "failure_sha256": guards.digest(state["tasks"][1]["failure"]), "evidence": self.desc(self.proof),
                "write_call_settled": True, "write_outcome_audited": True, "additional_write_performed": False}})

    def approve(self):
        return self.f.cli("approve-dependencies", "--state", self.f.state,
                          "--review", self.f.obs("deps.json", self.dependencies()))

    def repair(self):
        state = self.state(); task = state["tasks"][1]
        qa = self.f.source("qa.json", {"status": "PASS_LOCAL_REPAIR_CANDIDATE", "code_hashes": guards.code_hashes()})
        return dict(self.base_review("weekly-transport-repair.v1"), task_key="report_values",
            failure_sha256=guards.digest(task["failure"]), code_hashes=guards.code_hashes(),
            supported_binding={"kind": "pasteIndex", "control_id": "sheet-context-menu-paste"},
            binding_evidence=self.desc(self.proof), qa_evidence=self.desc(qa), unchanged_audit={
                "observed_scope": self.pre["observed_scope"], "target_table_id": "sheet-1", "target_range": "A1:B2",
                "write_call_settled": True, "write_outcome_audited": True, "additional_write_performed": False,
                "original_values": [["old"]], "observed_values": [["old"]],
                "original_evidence": self.desc(self.proof), "current_evidence": self.desc(self.proof)})

    def control(self):
        return {"control_id": "sheet-context-menu-paste", "role": "menuitem", "text": "粘贴⌘+V",
                "index": 653, "unique_count": 1, "rect": {"x": 661, "y": 225, "width": 232, "height": 32},
                "task_key": "report_values", "observed_scope": self.pre["observed_scope"],
                "target_table_id": "sheet-1", "target_range": "A1:B2", "evidence_ref": "fixture://fresh-AX-and-selection"}

    def test_reviewed_independent_work_runs_without_erasing_failed_or_done_and_never_false_ready(self):
        self.fail_twice(); before = self.state(); self.approve()
        self.assertEqual(self.r.inspect()["current"]["task_key"], "report_prose")
        task = before["tasks"][2]
        pre = {"task_key": "report_prose", "observed_scope": task["intent"]["scope"], "current_text": "本周：旧",
               "selected_span_text": "旧", "selected_span_start": 3, "selected_span_end": 4}
        token = self.r.begin(pre)["ticket"]; self.r.claim(token)
        self.r.record({"task_key": "report_prose", "observed_scope": task["intent"]["scope"],
            "observed_text": "本周：新", "observed_inline_style_runs": [{"start": 0, "end": 4, "bold": False}],
            "observed_result_ref": "fixture://prose-readback"})
        self.assertEqual(self.state()["tasks"][:2], before["tasks"][:2])
        self.assertEqual(self.r.inspect()["status"], "BLOCKED")
        self.assertEqual(self.f.cli("next", "--state", self.f.state)["status"], "BLOCKED")
        with self.assertRaises(RuntimeError_): self.r.claim(token)

    def test_graph_rejects_missing_duplicate_backward_and_omitted_structure_or_same_component(self):
        self.fail_twice()
        review = self.dependencies(); state = self.state()
        for edit in (lambda r: r["depends_on"].pop("report_values"),
                     lambda r: r["depends_on"]["report_prose"].clear(),
                     lambda r: r["depends_on"]["report_prose"].extend(["copy"]),
                     lambda r: r["depends_on"]["copy"].append("report_prose")):
            bad = copy.deepcopy(review); edit(bad)
            with self.assertRaises(ValueError): guards.validate_graph(bad, state)
        state["tasks"][2]["intent"]["scope"]["anchor"] = "report_values"
        state["tasks"][2]["intent"]["target_table_id"] = "sheet-1"
        with self.assertRaises(ValueError): guards.validate_graph(review, state)
        state["tasks"][1]["intent"]["recipe_id"] = "sheet_structure_v1"
        with self.assertRaises(ValueError): guards.validate_graph(review, state)

    def test_pending_unknown_and_unsettled_or_missing_audit_runtime_never_bypassed(self):
        ticket = self.r.begin(self.pre)["ticket"]; self.r.claim(ticket)
        self.f.cli("fail", "--state", self.f.state, "--evidence", "fixture://failed", "--reason", "failed")
        for settled, audit in ((False, "fixture://audit"), (True, "")):
            rt = json.loads(self.r.path.read_text()); rt["tickets"][ticket].update(settled=settled, audit_ref=audit)
            self.r.path.write_text(json.dumps(rt))
            self.f.cli("approve-dependencies", "--state", self.f.state,
                       "--review", self.f.obs("bad-deps", self.dependencies()), expect=2)
        for status in ("pending", "unknown"):
            state = self.state(); state["tasks"][2]["status"] = status
            with self.assertRaises(ValueError): guards.assert_quiescent(state)

    def test_transport_repair_preserves_attempts_requires_native_binding_and_consumes_only_once(self):
        self.fail_twice(); self.approve(); before = self.state()
        self.f.cli("transport-repair", "--state", self.f.state, "--review", self.f.obs("repair.json", self.repair()))
        self.assertEqual(self.r.inspect()["current"]["task_key"], "report_values")
        self.assertEqual(self.state()["tasks"][1]["attempts"], 2)
        with self.assertRaises(RuntimeError_): self.r.begin(self.pre)
        control = self.control()
        token = self.r.begin(dict(self.pre, observed_paste_control=control))["ticket"]
        with self.assertRaises(RuntimeError_): self.r.claim(token)
        with self.assertRaises(RuntimeError_): self.r.claim(token, paste_control=dict(control, index=654))
        self.assertEqual(self.r.claim(token, paste_control=control)["status"], "DISPATCH_ONCE")
        with self.assertRaises(RuntimeError_): self.r.claim(token, paste_control=control)
        self.r.record(dict(task_key="report_values", observed_scope=self.pre["observed_scope"],
            observed_target_table_id="sheet-1", observed_table_identity_ref="fixture://native-table-identity",
            observed_values=[["id", "value"], ["001", "100"]],
            observed_result_ref="fixture://actual-new-cell"))
        after = self.state()["tasks"][1]
        self.assertEqual((after["attempts"], after["recovery_count"]), (3, 1))
        self.assertEqual(after["failure_history"], before["tasks"][1]["failure_history"])
        self.assertEqual(self.state()["tasks"][0], before["tasks"][0])
        self.f.cli("transport-repair", "--state", self.f.state, "--review", self.f.obs("again", self.repair()), expect=2)

    def test_transport_rejects_stale_state_wrong_scope_old_code_and_missing_qa(self):
        self.fail_twice()
        original = self.f.state.read_bytes()
        for key in ("state", "scope", "code", "qa", "changed", "oldbinding"):
            review = self.repair()
            if key == "state": review["expected_state_sha256"] = "0" * 64
            if key == "scope": review["unchanged_audit"]["target_range"] = "F1"
            if key == "code": review["code_hashes"]["weekly_ui_executor.mjs"] = "0" * 64
            if key == "qa": review["qa_evidence"]["sha256"] = "0" * 64
            if key == "changed": review["unchanged_audit"]["observed_values"] = [["changed"]]
            if key == "oldbinding": review["supported_binding"]["kind"] = "pasteText"
            self.f.cli("transport-repair", "--state", self.f.state, "--review", self.f.obs("bad-repair", review), expect=2)
            self.assertEqual(self.f.state.read_bytes(), original)

    def test_native_control_rejects_wrong_scope_stale_target_duplicates_and_text_span(self):
        intent = self.state()["tasks"][1]["intent"]
        for changes in ({"target_range": "F1"}, {"target_table_id": "old"}, {"unique_count": 2},
                        {"control_id": "inner-text"}, {"role": "text"}, {"index": True},
                        {"observed_scope": {"sheet": "other", "range": "A1:B2"}}):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                guards.paste_control(intent, dict(self.control(), **changes))

    def test_actual_js_sender_python_queue_native_repair_bridge_dispatches_once(self):
        self.fail_twice(); self.approve()
        self.f.cli("transport-repair", "--state", self.f.state, "--review", self.f.obs("repair.json", self.repair()))
        before = self.state()
        script = """
          const cfg = JSON.parse(process.argv[1]);
          const {createWeeklyExecutor} = await import(cfg.module);
          let clipboard='', clicks=0;
          const executor=createWeeklyExecutor({statePath:cfg.state,continuationPath:cfg.continuation,python:cfg.python});
          const tab={clipboard:{writeText:async v=>{clipboard=v},readText:async()=>clipboard},
            click:async index=>{if(index!==653)throw Error('wrong index');clicks++}};
          const options={tab,taskKey:'report_values',observeBefore:async()=>cfg.pre,
            resolveBinding:async()=>({ui_binding:{pasteIndex:653},ui_binding_ref:'fixture://fresh-AX',observed_paste_control:cfg.control}),
            observeAfter:async()=>({task_key:'report_values',observed_scope:cfg.pre.observed_scope,
              observed_target_table_id:'sheet-1',observed_table_identity_ref:'fixture://native-table-identity',
              observed_values:clipboard.trimEnd().split('\\n').map(r=>r.split('\\t')),observed_result_ref:'fixture://actual-pasted-value'})};
          const result=await executor.write(options);
          try{await executor.write(options)}catch(error){}
          console.log(JSON.stringify({result,clicks}));
        """
        config = {"module": Path(__file__).with_name("weekly_ui_executor.mjs").as_uri(), "state": str(self.f.state),
                  "continuation": str(self.continuation), "python": sys.executable, "pre": self.pre, "control": self.control()}
        proc = subprocess.run(["node", "--input-type=module", "-e", script, json.dumps(config)], capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(result["result"]["status"], "DONE", result)
        self.assertEqual(result["clicks"], 1)
        self.assertEqual(self.state()["tasks"][0], before["tasks"][0])
        self.assertEqual(self.state()["tasks"][1]["failure_history"], before["tasks"][1]["failure_history"])


if __name__ == "__main__":
    unittest.main()
