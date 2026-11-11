"""Readonly native noop reconciliation; synthetic state, never browser input."""
import copy
import json
import tempfile
import unittest
from pathlib import Path

import run_weekly_batch as batch
import weekly_resume_guards as guards
from test_native_resume_integration import NativeResumeFixture
from weekly_execution_runtime import Runtime, RuntimeError_


class ReconcileExistingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="weekly-existing-test-")
        self.f = f = NativeResumeFixture(self.temp.name)
        # Freeze a separate synthetic plan containing one actual text noop.
        payload = f.manifest["cells"]["cell_0"]
        payload.update(replacement_text="10", final_body="10")
        f.save("manifest.json", f.manifest)
        plan = json.loads(f.plan_path.read_text())
        plan["tasks"][1]["intent"].update(replacement_text="10", expected_text="10")
        for task in plan["tasks"][1:]:
            task["intent"]["expected_source_sha256"] = batch._sha256(f.manifest_path)
        f.save("plan.json", plan)
        f.state = f.root / "noop-state.json"
        f.r = Runtime(f.state, f.continuation, clock=lambda: f.now)
        f.r.runner("init", plan=str(f.plan_path))
        f.copied()
        f.r.rebind(f.review())
        self.observation = f.observation(f.r.inspect(), after=True)
        self.observation_path = f.save("existing-observation.json", self.observation)
        self.auth = f.save("authorization.json", {
            "schema": "weekly-code-repair-resume-authorization.v1", "run_id": plan["run_id"],
            "owner": f.identity["owner"], "cutoff": f.identity["target_cutoff"],
            "comparison_cutoff": f.identity["source_cutoff"], "target_period": f.identity["target_period"],
            "user_request": "Repair and continue same synthetic run, readonly noops permitted",
            "authorized": {"repair_installed_sender_and_queue": True, "resume_same_execution_state": True}})
        self.original_state = f.state.read_bytes()
        self.original_runtime = f.r.path.read_bytes()

    def tearDown(self):
        self.temp.cleanup()

    def review(self):
        f = self.f
        state = json.loads(f.state.read_text())
        task = state["tasks"][1]
        return {"schema": "weekly-reconcile-existing.v1", "expected_state_sha256": batch._sha256(f.state),
            "task_digest": guards.task_digest(state), "authorization": f.desc(self.auth),
            "decision_ref": "fixture://explicit-readonly-review", "task_key": task["task_key"],
            "source_sha256": task["intent"]["expected_source_sha256"],
            "controller_binding": task["runtime_binding"], "observation": f.desc(self.observation_path),
            "read_only": True, "reconcile_existing_authorized": True}

    def reconcile(self, review=None):
        path = self.f.save("reconcile-review.json", review or self.review())
        return self.f.r.runner("reconcile_existing", review=str(path))

    def test_exact_noop_completes_without_preflight_attempt_ticket_or_other_task_changes(self):
        f = self.f
        before = json.loads(self.original_state)
        result = self.reconcile()
        self.assertEqual(result["completion_mode"], "verified_existing")
        state, runtime = f.r.load()
        task = state["tasks"][1]
        self.assertEqual(task["attempts"], 0)
        self.assertNotIn("preflight_observation", task)
        self.assertEqual(batch._postcheck_errors(task, task["postcheck_observation"]), [])
        self.assertEqual(state["tasks"][:1] + state["tasks"][2:], before["tasks"][:1] + before["tasks"][2:])
        self.assertEqual(f.r.path.read_bytes(), self.original_runtime)
        self.assertEqual(f.r.inspect()["current"]["task_key"], "cell_1")
        self.assertNotEqual(f.r.inspect()["status"], "READY_FOR_FINAL_QA")
        # Required noops remain audited at the final consumer boundary.
        while f.r.inspect()["status"] == "NEXT_TASK":
            f.dispatch()
        self.assertEqual(f.r.inspect()["status"], "READY_FOR_FINAL_QA")
        self.assertEqual(f.sends, ["cell_1", "cell_2", "cell_3"])

    def test_wrong_text_style_identity_binding_or_source_is_rejected_without_state_write(self):
        mutations = [lambda o:o.update(observed_text="11"),
            lambda o:o["observed_inline_style_runs"][0].update(bold=True),
            lambda o:o["observed_native_table_cell"].update(cell_record="wrong"),
            lambda o:o["observed_native_table_cell"].update(cell_count=2),
            lambda o:o["observed_binding"].update(epoch=99),
            lambda o:o["observed_locator"].update(zone_id="wrong")]
        for mutate in mutations:
            changed = copy.deepcopy(self.observation); mutate(changed)
            self.f.save(self.observation_path.name, changed)
            with self.subTest(mutation=mutate), self.assertRaises((batch.BatchError, RuntimeError_, ValueError)):
                self.reconcile()
            self.assertEqual(self.f.state.read_bytes(), self.original_state)
        self.f.save(self.observation_path.name, self.observation)
        for change in ({"source_sha256": "0" * 64}, {"expected_state_sha256": "0" * 64},
                       {"controller_binding": {}}, {"read_only": False}, {"reconcile_existing_authorized": False},
                       {"task_key": "cell_1"}):
            review = self.review(); review.update(change)
            with self.subTest(change=change), self.assertRaises((batch.BatchError, RuntimeError_, ValueError)):
                self.reconcile(review)
            self.assertEqual(self.f.state.read_bytes(), self.original_state)

    def test_non_noop_pending_history_repair_and_attempts_are_ineligible(self):
        original = json.loads(self.original_state)
        variants = [{"status": "pending"}, {"attempts": 1}, {"attempts": False}, {"recovery_count": 1},
                    {"failure_history": []}, {"bounded_repair": {}}, {"preflight_observation": {}}]
        for change in variants:
            task = copy.deepcopy(original["tasks"][1]); task.update(change)
            with self.subTest(change=change), self.assertRaises(batch.BatchError):
                batch._existing_noop_task(task)
        task = copy.deepcopy(original["tasks"][2])
        with self.assertRaises(batch.BatchError): batch._existing_noop_task(task)
        changed = copy.deepcopy(original); changed["tasks"][1]["status"] = "pending"
        self.f.save(self.f.state.name, changed)
        with self.assertRaises((batch.BatchError, RuntimeError_, ValueError)): self.reconcile()
        self.assertEqual(json.loads(self.f.state.read_text()), changed)

    def test_unsettled_runtime_any_ticket_for_noop_and_unknown_queue_block(self):
        for token in [{"task_key":"cell_2", "status":"UNCERTAIN", "settled":False},
                      {"task_key":"cell_0", "status":"DONE", "attempt":0}]:
            rt = json.loads(self.original_runtime); rt["tickets"]["test"] = token
            self.f.save(self.f.r.path.name, rt)
            with self.subTest(token=token), self.assertRaises((batch.BatchError, RuntimeError_, ValueError)):
                self.reconcile()
            self.assertEqual(self.f.state.read_bytes(), self.original_state)

    def test_duplicate_or_mutated_receipt_never_reconciles_again(self):
        self.reconcile()
        committed = self.f.state.read_bytes()
        with self.assertRaises((batch.BatchError, RuntimeError_, ValueError)):
            self.f.r.runner("reconcile_existing", review=str(self.f.root / "reconcile-review.json"))
        self.assertEqual(self.f.state.read_bytes(), committed)
        self.f.r.load()
        # A changed persisted observation cannot keep DONE through integrity.
        state = json.loads(committed); state["tasks"][1]["postcheck_observation"]["observed_text"] = "wrong"
        with self.assertRaises((batch.BatchError, ValueError)): batch._validate_integrity(state)
        state = json.loads(committed)
        state["tasks"][1].pop("existing_reconciliation"); state["tasks"][1].pop("completion_mode")
        with self.assertRaises((batch.BatchError, ValueError)): batch._validate_integrity(state)

    def test_changed_source_or_evidence_bytes_reject_without_state_write(self):
        review = self.review()
        original = self.observation_path.read_text()
        self.f.save(self.observation_path.name, {**self.observation, "observed_text": "11"})
        with self.assertRaises((batch.BatchError, RuntimeError_, ValueError)): self.reconcile(review)
        self.assertEqual(self.f.state.read_bytes(), self.original_state)
        self.f.save(self.observation_path.name, json.loads(original))
        self.f.save(self.f.manifest_path.name, {"changed": True})
        with self.assertRaises((batch.BatchError, RuntimeError_, ValueError)): self.reconcile()
        self.assertEqual(self.f.state.read_bytes(), self.original_state)


if __name__ == "__main__":
    unittest.main()
