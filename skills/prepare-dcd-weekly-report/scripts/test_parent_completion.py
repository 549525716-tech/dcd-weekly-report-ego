"""Actual completed-run evidence is read-only; all initialization uses temp clones.

Set WEEKLY_COMPLETED_PARENT_FIXTURE to another compatible evidence directory.
These tests do not assert live writes or complete delivery acceptance.
"""
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import run_weekly_batch as batch
import weekly_parent_completion as parent_gate


FIXTURE = Path(os.environ.get("WEEKLY_COMPLETED_PARENT_FIXTURE",
    str(Path(__file__).parent / "private-parent-not-bundled")))


@unittest.skipUnless((FIXTURE / "native-tag-batch.json").is_file(), "completed parent fixture unavailable")
class ParentCompletionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="weekly-parent-coverage-test-")
        self.root = Path(self.temp.name)
        self.original_paths = [FIXTURE / "execution-state.json", FIXTURE / "execution-state.json.runtime.json"]
        self.original_hashes = [batch._sha256(p) for p in self.original_paths]
        self.state, self.runtime = (self.root / p.name for p in self.original_paths)
        for source, destination in zip(self.original_paths, (self.state, self.runtime)):
            shutil.copy2(source, destination)
        self.parent = json.loads(self.state.read_text())
        self.plan = json.loads((FIXTURE / "native-tag-batch.json").read_text())
        self.plan_path = self.root / "supplement-plan.json"
        self.plan["parent_completion"] = {"schema": "weekly-parent-completion.v1",
            "state": self.desc(self.state), "runtime": self.desc(self.runtime), "scope_revision": "4",
            "native_snapshot": self.desc(FIXTURE / "ui/native-tags-metadata-native-after.json")}
        self.child_state = self.root / "child-state.json"

    def tearDown(self):
        self.assertEqual([batch._sha256(p) for p in self.original_paths], self.original_hashes)
        self.temp.cleanup()

    def desc(self, path):
        return {"path": str(path), "sha256": batch._sha256(path)}

    def validate(self, plan=None):
        value = plan or self.plan
        batch._atomic_save(self.plan_path, value)
        return batch._validate_update_plan(value, self.plan_path)

    def test_actual_cli_init_preserves_parent_and_required_new_scope(self):
        batch._atomic_save(self.plan_path, self.plan)
        profile_dir = FIXTURE.parent.parent
        result = subprocess.run([sys.executable, batch.__file__, "init", "--plan", str(self.plan_path),
            "--state", str(self.child_state)], cwd=profile_dir, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        state = batch._load_state(self.child_state)
        self.assertEqual(len(state["tasks"]), 3)
        self.assertTrue(all(t["status"] == "outstanding" and t["attempts"] == 0 for t in state["tasks"]))
        self.assertTrue(set(state["required_task_keys"]).isdisjoint(self.parent["required_task_keys"]))
        self.assertEqual(state["parent_completion"], self.plan["parent_completion"])
        self.assertEqual([batch._sha256(p) for p in (self.state, self.runtime)], self.original_hashes)
        batch._validate_integrity(state)
        # Every later child integrity call must recheck the immutable parent.
        changed = copy.deepcopy(self.parent); changed["not_verified"] = False
        batch._atomic_save(self.state, changed)
        with self.assertRaisesRegex(ValueError, "SHA"):
            batch._validate_integrity(state)

    def test_wrong_parent_identity_hash_revision_or_nonexisting_draft_rejects(self):
        changes = [lambda p:p["parent_completion"]["state"].update(sha256="0" * 64),
            lambda p:p["run_identity"].update(owner="other"),
            lambda p:p["run_identity"].update(report_url="https://example.invalid/other"),
            lambda p:p["run_identity"].update(target_cutoff="2026-11-05"),
            lambda p:p["run_identity"].update(target_period="2026-11-W2"),
            lambda p:p["run_identity"].update(scope_revision="5"),
            lambda p:p["parent_completion"].update(scope_revision="5"),
            lambda p:p.update(mode="amendment", prior_acceptance_ref="not-an-acceptance"),
            lambda p:p["parent_completion"].update(unreviewed_coverage=["daily_vehicle"])]
        for change in changes:
            value = copy.deepcopy(self.plan); change(value)
            with self.subTest(change=change), self.assertRaises((batch.BatchError, ValueError, KeyError, TypeError)):
                self.validate(value)
        self.assertFalse(self.child_state.exists())

    def test_unfinished_parent_missing_receipt_and_unsettled_runtime_reject(self):
        for change in [lambda p:p["tasks"][-1].update(status="outstanding"),
                       lambda p:p["tasks"][-1].update(status="pending"),
                       lambda p:p["tasks"][-1].pop("postcheck_observation"),
                       lambda p:p["required_task_keys"].pop()]:
            value = copy.deepcopy(self.parent); change(value)
            batch._atomic_save(self.state, value)
            self.plan["parent_completion"]["state"] = self.desc(self.state)
            with self.subTest(change=change), self.assertRaises((batch.BatchError, ValueError, KeyError, TypeError)):
                self.validate()
        shutil.copy2(self.original_paths[0], self.state)
        self.plan["parent_completion"]["state"] = self.desc(self.state)
        original = json.loads(self.runtime.read_text())
        for change in [lambda r:r.update(incident={"reason":"unresolved"}),
                       lambda r:r["tickets"].update(unknown={"status":"UNCERTAIN", "settled":False}),
                       lambda r:r.pop("tickets")]:
            value = copy.deepcopy(original); change(value)
            batch._atomic_save(self.runtime, value)
            self.plan["parent_completion"]["runtime"] = self.desc(self.runtime)
            with self.subTest(change=change), self.assertRaises((batch.BatchError, ValueError, KeyError, TypeError)):
                self.validate()

    def test_source_proof_and_failure_audit_are_not_optional(self):
        # Parent receipt checker is reused, including its archived original epoch.
        p = copy.deepcopy(self.parent)
        t = next(t for t in p["tasks"] if t["task_key"] == "values_independent_summary_A2_E2")
        t["postcheck_observation"].pop("write_outcome_audited")
        with self.assertRaisesRegex(ValueError, "audit"):
            parent_gate._parent_receipts(p, batch)
        # Inject a missing inner hashed proof at the file-read boundary only;
        # all real parent/source files stay byte-for-byte unchanged.
        old_read = Path.read_text
        paths = {Path(t["intent"]["source_file"]) for t in self.parent["tasks"]}
        def read(path, *a, **kw):
            result = old_read(path, *a, **kw)
            if path in paths:
                try: doc = json.loads(result)
                except ValueError: return result
                if isinstance(doc, dict) and "weekly_business_contract" in doc:
                    doc["source_hashes"] = {}
                    return json.dumps(doc, ensure_ascii=False)
            return result
        with patch.object(Path, "read_text", read), self.assertRaises((batch.BatchError, ValueError)):
            self.validate()

    def test_overlap_reused_key_formula_non_tag_and_bad_native_identity_reject(self):
        changes = [lambda p:p["tasks"][0]["intent"].update(target_range="A2:B3"),
            lambda p:p["tasks"][0]["intent"].update(target_sheet="other"),
            lambda p:p["tasks"][0]["intent"]["ui_target_context"].update(record_id="other"),
            lambda p:p["tasks"][0].update(stage="sync"),
            lambda p:p["tasks"][0]["intent"].update(recipe_id="sheet_format_v1"),
            lambda p:p["tasks"][0]["intent"].update(table_identity_ref="unrelated-native-file")]
        for change in changes:
            value = copy.deepcopy(self.plan); change(value)
            with self.subTest(change=change), self.assertRaises((batch.BatchError, ValueError, KeyError, TypeError)):
                self.validate(value)
        value = copy.deepcopy(self.plan); key = self.parent["tasks"][1]["task_key"]
        value["tasks"][0]["task_key"] = key; value["tasks"][0]["intent"]["task_key"] = key
        value["required_task_keys"][0] = key
        with self.assertRaises((batch.BatchError, ValueError)): self.validate(value)

    def test_actual_native_dv_id_owner_and_allowed_values_are_mandatory(self):
        original_feed = parent_gate.NativeSheets.feed
        for change in [lambda rows:rows[1][0].update(text="999999999"),
                       lambda rows:rows[1][3].update(text="other owner"),
                       lambda rows:rows[1][9]["attrs"].pop("data-data-validation"),
                       lambda rows:rows[1][9]["attrs"].update({"data-sheet-formula-id":"not-a-tag"}),
                       lambda rows:rows[1][9]["attrs"].update({"data-data-validation":json.dumps({"type":"list","formulas":["other"],"options":{"supportMultipleValues":False,"ignoreCase":False,"shouldHighlightValidData":True}})})]:
            def feed(parser, text):
                original_feed(parser, text)
                change(parser.tables["Q5oedTApsoN5KKxPmEocWANOnbd"])
            with self.subTest(change=change), patch.object(parent_gate.NativeSheets, "feed", feed):
                with self.assertRaises((batch.BatchError, ValueError)):
                    self.validate()

    def test_runtime_event_ticket_ledger_is_bidirectional_and_cannot_be_erased(self):
        original = json.loads(self.runtime.read_text())
        parent_gate._runtime_ledger(self.parent, original)
        key = next(iter(original["tickets"]))
        other = next(t["task_key"] for k, t in original["tickets"].items()
                     if t["task_key"] != original["tickets"][key]["task_key"])
        changes = [lambda r:r.update(tickets={}), lambda r:r["tickets"].pop(key),
            lambda r:r["tickets"][key].update(task_key=other),
            lambda r:r.update(events=[e for e in r["events"] if not (e.get("ticket") == key and e["kind"] == "prepared")]),
            lambda r:next(e for e in r["events"] if e.get("ticket") == key and e["kind"] == "prepared").update(task_key=other),
            lambda r:next(e for e in r["events"] if e["kind"] == "dispatched").update(ticket="missing"),
            lambda r:r["tickets"].update(orphan=copy.deepcopy(r["tickets"][key])),
            lambda r:r["tickets"][key].update(attempt=0)]
        for change in changes:
            value = copy.deepcopy(original); change(value)
            with self.subTest(change=change), self.assertRaises(ValueError):
                parent_gate._runtime_ledger(self.parent, value)
        erased = copy.deepcopy(original); erased["tickets"] = {}
        batch._atomic_save(self.runtime, erased)
        self.plan["parent_completion"]["runtime"] = self.desc(self.runtime)
        with self.assertRaisesRegex(ValueError, "missing ticket"):
            self.validate()

    def test_runtime_coverage_is_anchored_to_every_parent_transport_attempt(self):
        original = json.loads(self.runtime.read_text())
        done = next(k for k, t in original["tickets"].items() if t["status"] == "DONE")
        revoked = next(k for k, t in original["tickets"].items() if t["status"] == "REVOKED")
        other = next(k for k, t in original["tickets"].items() if t["status"] == "DONE" and k != done)
        def remove_both(runtime, key):
            runtime["tickets"].pop(key)
            runtime["events"] = [e for e in runtime["events"] if e.get("ticket") != key]
        def duplicate_pair(runtime):
            runtime["tickets"][other]["task_key"] = runtime["tickets"][done]["task_key"]
            runtime["tickets"][other]["attempt"] = runtime["tickets"][done]["attempt"]
            for event in runtime["events"]:
                if event.get("ticket") == other and "task_key" in event:
                    event["task_key"] = runtime["tickets"][done]["task_key"]
        def fake_ticket(runtime):
            # Preserve a complete-looking lifecycle, but borrow another task's
            # transport data rather than the actual sealed final receipt.
            runtime["tickets"][done] = {**runtime["tickets"][other],
                "task_key": runtime["tickets"][done]["task_key"], "attempt": runtime["tickets"][done]["attempt"]}
        changes = [lambda r:r.update(tickets={}, events=[]), lambda r:remove_both(r, done),
            lambda r:remove_both(r, revoked), duplicate_pair, fake_ticket,
            lambda r:r["tickets"][done].update(attempt=0), lambda r:r["tickets"][done].update(attempt=True),
            lambda r:r["tickets"][done].update(attempt=1000), lambda r:r["tickets"][done].update(result_ref="wrong"),
            lambda r:r["tickets"][done].pop("dispatched_at"),
            lambda r:r["tickets"][done].update(preflight_digest="0" * 64),
            lambda r:r["tickets"][done].update(action_digest="0" * 64),
            lambda r:r["tickets"][revoked].update(audit_ref="wrong"),
            lambda r:r.update(events=[e for e in r["events"] if not (e.get("ticket") == done and e["kind"] == "local_effect_verified")]),
            lambda r:r.update(events=list(reversed(r["events"]))),
            lambda r:r["events"].append(copy.deepcopy(next(e for e in r["events"] if e.get("ticket") == done and e["kind"] == "dispatched")))]
        for change in changes:
            runtime = copy.deepcopy(original); change(runtime)
            with self.subTest(change=change), self.assertRaises(ValueError):
                parent_gate._runtime_ledger(self.parent, runtime)
        noop = next(t for t in self.parent["tasks"] if t.get("completion_mode") == "verified_existing")
        runtime = copy.deepcopy(original); runtime["tickets"][done].update(task_key=noop["task_key"], attempt=0)
        with self.assertRaises(ValueError): parent_gate._runtime_ledger(self.parent, runtime)
        # Exact coverage and digest checks preserve the genuine ledger.
        parent_gate._runtime_ledger(self.parent, original)
        for change in changes[:3]:
            runtime = copy.deepcopy(original); change(runtime)
            batch._atomic_save(self.runtime, runtime)
            self.plan["parent_completion"]["runtime"] = self.desc(self.runtime)
            with self.assertRaisesRegex(ValueError, "exactly cover"):
                self.validate()


if __name__ == "__main__": unittest.main()
