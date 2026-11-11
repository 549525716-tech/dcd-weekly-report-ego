"""Self-contained sealed-checkpoint progress and current-observation regressions.

Generated V2 native fixtures only. No archived report, browser, source rewrite,
or weakening of the current-task identity gate is involved.
"""
import copy
import json
import tempfile
import unittest

import run_weekly_batch as batch
from check_write_intent import check, _manifest_payload
from weekly_execution_runtime import Runtime
from test_native_resume_integration import NativeResumeFixture


class NativeCheckpointProgressTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="native-checkpoint-test-")
        self.f = NativeResumeFixture(self.temp.name)
        f = self.f
        f.copied()
        f.dispatch()
        ticket = f.dispatch(ambiguous=True)
        f.r.audit(ticket, "fixture://settled-original-call", True)
        f.r.rebind(f.review())
        self.bound_state = batch._load_state(f.state)
        # Completing the former checkpoint task must not force a new rebind.
        f.r.record(f.observation(f.r.inspect(), after=True))
        self.state = batch._load_state(f.state)
        self.paths = [f.state, f.r.path]
        self.hashes = {p: batch._sha256(p) for p in self.paths}

    def tearDown(self):
        for path, sha in self.hashes.items():
            self.assertEqual(batch._sha256(path), sha)
        self.f.invariants()
        self.temp.cleanup()

    def b2_current(self):
        # cell_1 stands for the interrupted G6 operation; cell_2 is the next
        # untouched task. Unlike the old mutable archive, both are generated.
        return copy.deepcopy(self.state)

    def test_actual_load_uses_sealed_g6_checkpoint_without_rebinding(self):
        before = copy.deepcopy(self.state)
        runtime = Runtime(self.f.state, self.f.continuation, clock=lambda: self.f.now)
        state, rt = runtime.load()  # load/view are read-only for this DONE receipt.
        view = runtime.view(state, rt)
        self.assertEqual(state, before)
        checkpoint = state["binding_chain"][0]["progress_checkpoint"]
        self.assertEqual(next(t["task_key"] for t in checkpoint if t["status"] != "done"), "cell_1")
        self.assertEqual(view["status"], "NEXT_TASK")
        self.assertEqual(view["current"]["task_key"], "cell_2")
        self.assertEqual(len(state["binding_chain"]), 1)

    def test_b2_then_later_tasks_advance_without_changing_historical_checkpoint(self):
        state = self.b2_current()
        chain = copy.deepcopy(state["binding_chain"])
        expected = batch._validate_binding_chain(state)
        for until in ("cell_2", "cell_3"):
            with self.subTest(until=until):
                progressed = copy.deepcopy(state)
                for task in progressed["tasks"]:
                    task["status"] = "done"  # Synthetic in-memory progression.
                    if task["task_key"] == until:
                        break
                self.assertEqual(batch._validate_binding_chain(progressed), expected)
                self.assertEqual(progressed["binding_chain"], chain)

    def test_new_unsealed_projection_still_requires_current_b2_identity(self):
        state = self.b2_current()
        with self.assertRaisesRegex(batch.BatchError, "current task stable record"):
            batch._binding_projection(state, state["binding_chain"][0]["review"])

    def test_changed_sealed_checkpoint_cannot_nominate_an_uncaptured_task(self):
        state = self.b2_current()
        entry = state["binding_chain"][0]
        next(t for t in entry["progress_checkpoint"] if t["task_key"] == "cell_1")["status"] = "done"
        with self.assertRaisesRegex(batch.BatchError, "hash chain"):
            batch._validate_binding_chain(state)
        entry["sha256"] = batch._review_digest({k: v for k, v in entry.items() if k != "sha256"})
        with self.assertRaisesRegex(batch.BatchError, "current task stable record"):
            batch._validate_binding_chain(state)

    def test_current_b2_preflight_cannot_reuse_g6_or_old_binding_scope_or_table(self):
        f = self.f
        # Add a synthetic scalar-sheet task only to an in-memory projection of
        # the sealed checkpoint. It uses the actual generated table record,
        # not a native text cell pretending to be a sheet.
        source = f.save("checkpoint-sheet.json", {"tables": {"b2": {"values_tsv": "100\n"}}})
        old_block = str(f.target["blockIds"][f.target["recordIds"].index("t-table")])
        intent = {"task_key": "b2", "recipe_id": "sheet_values_v1", "scope": f.scope("block:" + old_block),
                  "source_file": str(source), "expected_source_sha256": batch._sha256(source),
                  "ui_target_context": {"block_id": old_block, "record_id": "t-table"},
                  "target_table_id": old_block, "table_identity_ref": "fixture://generated-table",
                  "target_range": "B2", "payload_pointer": "/tables/b2", "text_format": "tsv",
                  "transport": "session_explicit_paste"}
        task = {"task_key": "b2", "stage": "author", "status": "outstanding", "intent": intent}
        state = copy.deepcopy(self.bound_state)
        state["tasks"].append(task)
        locators, _ = batch._binding_projection(state, state["binding_chain"][0]["review"])
        g6 = next(t for t in state["tasks"] if t["task_key"] == "cell_1")
        task.update(runtime_locator=locators["b2"], runtime_binding=g6["runtime_binding"])
        effective = batch.effective_runtime_intent(task)
        errors = []
        payload, _ = _manifest_payload(effective, errors)
        self.assertEqual(errors, [])
        observation = {"task_key": task["task_key"], "observed_scope": task["runtime_locator"]["scope"],
                       "observed_binding": task["runtime_binding"], "observed_locator": task["runtime_locator"],
                       "binding_result_ref": "fixture://current-binding", "locator_result_ref": "fixture://current-B2",
                       "clipboard_text": payload, "observed_target_table_id": effective["target_table_id"],
                       "observed_table_identity_ref": "fixture://current-table"}
        self.assertEqual(check(batch._check_observation(task, observation, "preflight")), [])
        mutations = [lambda o: o.update(observed_locator=g6["runtime_locator"]),
                     lambda o: o["observed_binding"].update(epoch=0),
                     lambda o: o.update(observed_scope=task["intent"]["scope"]),
                     lambda o: o.update(observed_target_table_id=task["intent"]["target_table_id"]),
                     lambda o: o["observed_locator"].update(zone_id="wrong-zone")]
        for mutate in mutations:
            wrong = copy.deepcopy(observation)
            mutate(wrong)
            with self.assertRaises(batch.BatchError):
                batch._check_observation(task, wrong, "preflight")


if __name__ == "__main__":
    unittest.main()
