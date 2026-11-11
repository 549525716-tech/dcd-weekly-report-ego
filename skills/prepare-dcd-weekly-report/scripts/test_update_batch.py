#!/usr/bin/env python3
"""Bounded amendment/sheet-update fixtures and regressions; never live evidence."""
from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import run_weekly_batch as batch


class UpdateBatchFixture:
    """Reusable synthetic fixture for queue/runtime/real-adapter bridge tests.

    Public API: plan, plan_path, state_path, source_path, task(key), preflight(key),
    postcheck(key), write_plan(), call(command, **args). No browser is contacted.
    """
    def __init__(self, root: Path, mode: str = "amendment"):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.plan_path = self.root / "update-plan.json"
        self.state_path = self.root / "update-state.json"
        self.source_path = self.root / "update-source.json"
        self.identity = {"owner": "测试负责人", "report_url": "https://example.invalid/report",
                         "target_period": "2026-10-W2", "target_cutoff": "2026-10-09",
                         "scope_revision": "bounded-update-1"}
        self.source = {"schema": "weekly-update-source.v1", "owner": self.identity["owner"],
                       "cutoff": self.identity["target_cutoff"],
                       "prose": {"replacement_text": "3家，车源增长6"},
                       "tables": {"support": {"values_tsv": "3\t6\n"}}}
        self.write_json(self.source_path, self.source)
        prose = self.make_task("report_prose", "author", "prose_inline_v1")
        old = "1、按报表口径，回捞及新签1家，车源增长1台"
        final = "1、按报表口径，回捞及新签3家，车源增长6台"
        prose["intent"].update(expected_old_text=old, expected_selected_span="1家，车源增长1",
                               selected_span_text="1家，车源增长1", selected_span_start=13,
                               selected_span_end=21, replacement_text="3家，车源增长6",
                               expected_text=final,
                               expected_inline_style_runs=[{"start": 0, "end": len(final), "bold": False}])
        sheet = self.make_task("support_update", "sync", "sheet_values_v1")
        sheet["intent"].update(payload_pointer="/tables/support", text_format="tsv",
                               target_sheet="vehicle-plan", target_range="B14:C14",
                               transport="session_explicit_paste",
                               owner_identity={"owner": self.identity["owner"], "cell": "A14"})
        sheet["verified_target"].update(sheet="vehicle-plan", range="B14:C14")
        tasks = [prose, sheet] if mode == "amendment" else [sheet]
        self.plan = {"schema": "weekly-update-batch.v1", "mode": mode,
                     "run_id": "synthetic-update-1", "run_identity": copy.deepcopy(self.identity),
                     "authorization_ref": "user://current-bounded-scope",
                     "required_task_keys": [task["task_key"] for task in tasks], "tasks": tasks}
        if mode == "amendment":
            self.plan["prior_acceptance_ref"] = "fixture://accepted-2026-10-W2"
        self.write_plan()

    @staticmethod
    def write_json(path: Path, value: dict) -> None:
        path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True), encoding="utf-8")

    def make_task(self, key: str, stage: str, recipe: str) -> dict:
        scope = {"url": self.identity["report_url"], "week": self.identity["target_period"], "anchor": key}
        return {"task_key": key, "stage": stage, "route_key": "fixture/existing/" + recipe,
                "intent": {"task_key": key, "recipe_id": recipe, "scope": scope,
                           "source_file": self.source_path.name,
                           "expected_source_sha256": hashlib.sha256(self.source_path.read_bytes()).hexdigest()},
                "verified_target": {"scope": copy.deepcopy(scope), "owner": self.identity["owner"],
                                    "period": self.identity["target_period"],
                                    "scope_revision": self.identity["scope_revision"],
                                    "existing_target": True, "preflight_ref": "fixture://fresh-existing-target"}}

    def write_plan(self) -> None:
        self.write_json(self.plan_path, self.plan)

    def task(self, key: str) -> dict:
        return next(task for task in self.plan["tasks"] if task["task_key"] == key)

    def observed_identity(self, key: str) -> dict:
        target = self.task(key)["verified_target"]
        observed = {"url": target["scope"]["url"], "anchor": target["scope"]["anchor"],
                    "owner": target["owner"], "period": target["period"]}
        if "sheet" in target:
            observed.update(sheet=target["sheet"], range=target["range"])
        return observed

    def common_observation(self, key: str) -> dict:
        task = self.task(key)
        value = {"task_key": key, "observed_scope": copy.deepcopy(task["intent"]["scope"]),
                 "observed_target_identity": self.observed_identity(key),
                 "target_identity_result_ref": "fixture://fresh-target-identity"}
        if task["stage"] == "sync":
            value.update(observed_owner_identity=copy.deepcopy(task["intent"]["owner_identity"]),
                         owner_identity_result_ref="fixture://fresh-owner-row")
        return value

    def preflight(self, key: str) -> dict:
        intent = self.task(key)["intent"]
        result = self.common_observation(key)
        if intent["recipe_id"] == "prose_inline_v1":
            result.update(current_text=intent["expected_old_text"],
                          selected_span_text=intent["expected_selected_span"],
                          selected_span_start=intent["selected_span_start"],
                          selected_span_end=intent["selected_span_end"])
        else:
            result["clipboard_text"] = "3\t6\n"
        return result

    def postcheck(self, key: str) -> dict:
        intent = self.task(key)["intent"]
        result = self.common_observation(key)
        result["observed_result_ref"] = "fixture://fresh-output"
        if intent["recipe_id"] == "prose_inline_v1":
            result.update(observed_text=intent["expected_text"],
                          observed_inline_style_runs=copy.deepcopy(intent["expected_inline_style_runs"]))
        else:
            result["observed_values"] = [["3", "6"]]
        return result

    def call(self, command: str, **kwargs) -> tuple[int, dict]:
        args = {"state": str(self.state_path), **kwargs}
        if command == "init":
            args.setdefault("plan", str(self.plan_path))
        for name in ("observation", "review"):
            if isinstance(args.get(name), dict):
                path = self.root / (command + "-" + name + ".json")
                self.write_json(path, args[name])
                args[name] = str(path)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            try:
                code = getattr(batch, "cmd_" + command.replace("-", "_"))(argparse.Namespace(**args))
            except (batch.BatchError, OSError, ValueError, KeyError, TypeError) as exc:
                code = batch._emit({"ok": False, "error": str(exc)}, 2)
        return code, json.loads(output.getvalue())


class UpdateBatchTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.fixture = UpdateBatchFixture(self.root)

    def tearDown(self):
        self.temp.cleanup()

    def call(self, command, *, expect=0, **kwargs):
        code, result = self.fixture.call(command, **kwargs)
        self.assertEqual(code, expect, result)
        return result

    def test_amendment_runs_without_copy_and_preserves_historical_file(self):
        history = self.root / "historical-acceptance.json"
        history.write_bytes(b'{"status":"VERIFIED","immutable_history":true}\n')
        original = history.read_bytes()
        self.fixture.plan["prior_acceptance_ref"] = str(history)
        self.fixture.write_plan()
        initialized = self.call("init")
        self.assertEqual(initialized["plan_variant"], "bounded_update")
        for key in ("report_prose", "support_update"):
            self.assertEqual(self.call("next")["current"]["task_key"], key)
            self.assertEqual(self.call("begin", observation=self.fixture.preflight(key))["status"], "PENDING_UI_WRITE")
            self.call("record", observation=self.fixture.postcheck(key))
        self.assertEqual(self.call("next")["status"], "READY_FOR_FINAL_QA")
        self.assertEqual(history.read_bytes(), original)
        state_bytes = self.fixture.state_path.read_bytes()
        self.call("init", expect=2)
        self.assertEqual(self.fixture.state_path.read_bytes(), state_bytes)
        self.call("attach", plan=str(self.fixture.plan_path), expect=2)

    def test_sheet_update_requires_no_prior_acceptance_or_copy(self):
        self.fixture = UpdateBatchFixture(self.root, "sheet_update")
        self.call("init")
        self.call("begin", observation=self.fixture.preflight("support_update"))
        self.call("record", observation=self.fixture.postcheck("support_update"))
        state = json.loads(self.fixture.state_path.read_text())
        self.assertEqual(state["mode"], "sheet_update")
        self.assertNotIn("prior_acceptance_ref", state)
        self.assertEqual(len(state["tasks"]), 1)
        self.assertEqual(self.call("next")["status"], "READY_FOR_FINAL_QA")

    def test_reject_missing_identity_authority_and_amendment_acceptance(self):
        baseline = copy.deepcopy(self.fixture.plan)
        for key in ("authorization_ref", "prior_acceptance_ref", "run_identity"):
            self.fixture.plan = copy.deepcopy(baseline)
            del self.fixture.plan[key]
            self.fixture.write_plan()
            with self.subTest(missing=key):
                self.call("init", expect=2)
        for key in baseline["run_identity"]:
            self.fixture.plan = copy.deepcopy(baseline)
            self.fixture.plan["run_identity"][key] = ""
            self.fixture.write_plan()
            with self.subTest(blank=key):
                self.call("init", expect=2)
        self.fixture.plan = copy.deepcopy(baseline)
        self.fixture.plan["run_identity"]["target_cutoff"] = "20261009"
        self.fixture.write_plan()
        self.call("init", expect=2)

    def test_update_source_requires_matching_owner_cutoff_and_immutable_hash(self):
        original = copy.deepcopy(self.fixture.source)
        for field, value in (("owner", "其他人"), ("cutoff", "2026-10-02"), ("owner", None)):
            data = dict(original, **{field: value})
            self.fixture.write_json(self.fixture.source_path, data)
            digest = hashlib.sha256(self.fixture.source_path.read_bytes()).hexdigest()
            for task in self.fixture.plan["tasks"]:
                task["intent"]["expected_source_sha256"] = digest
            self.fixture.write_plan()
            with self.subTest(field=field, value=value):
                self.call("init", expect=2)
        self.fixture = UpdateBatchFixture(self.root)
        self.call("init")
        self.fixture.source_path.write_text("source changed", encoding="utf-8")
        self.call("next", expect=2)

    def test_target_boundaries_new_sheet_wrong_period_scope_owner_and_range_rejected(self):
        base = copy.deepcopy(self.fixture.plan)
        changes = [("existing_target", False), ("preflight_ref", "clipboard://input"),
                   ("owner", "其他人"), ("period", "2026-10-W1"),
                   ("scope_revision", "old"), ("range", "B5:C5"),
                   ("sheet", "new-unrequested-sheet")]
        for key, value in changes:
            self.fixture.plan = copy.deepcopy(base)
            self.fixture.plan["tasks"][1]["verified_target"][key] = value
            self.fixture.write_plan()
            with self.subTest(changed=key):
                self.call("init", expect=2)
        self.fixture.plan = copy.deepcopy(base)
        self.fixture.plan["tasks"][0]["intent"]["scope"]["week"] = "history"
        self.fixture.write_plan()
        self.call("init", expect=2)

    def test_sheet_update_rejects_author_structure_and_multi_owner_ranges(self):
        self.fixture = UpdateBatchFixture(self.root, "sheet_update")
        base = copy.deepcopy(self.fixture.plan)
        for key, value in (("stage", "author"), ("recipe_id", "sheet_structure_v1"),
                           ("owner", "其他人"), ("cell", "A5"), ("target_range", "B13:C14")):
            self.fixture.plan = copy.deepcopy(base)
            task = self.fixture.plan["tasks"][0]
            if key == "stage":
                task[key] = value
            elif key in {"owner", "cell"}:
                task["intent"]["owner_identity"][key] = value
            else:
                task["intent"][key] = value
            self.fixture.write_plan()
            with self.subTest(changed=key):
                self.call("init", expect=2)

    def test_both_phases_require_fresh_exact_target_and_owner_evidence(self):
        self.fixture = UpdateBatchFixture(self.root, "sheet_update")
        self.call("init")
        before = self.fixture.state_path.read_bytes()
        for field in ("observed_target_identity", "target_identity_result_ref",
                      "observed_owner_identity", "owner_identity_result_ref"):
            obs = self.fixture.preflight("support_update")
            del obs[field]
            with self.subTest(missing=field):
                self.call("begin", observation=obs, expect=2)
                self.assertEqual(self.fixture.state_path.read_bytes(), before)
        for field in self.fixture.observed_identity("support_update"):
            obs = self.fixture.preflight("support_update")
            obs["observed_target_identity"][field] = "wrong"
            self.call("begin", observation=obs, expect=2)
        self.call("begin", observation=self.fixture.preflight("support_update"))
        post = self.fixture.postcheck("support_update")
        post["observed_target_identity"]["sheet"] = "other-sheet"
        self.assertEqual(self.call("record", observation=post, expect=2)["status"], "BLOCKED")

    def test_sealed_update_plan_and_target_state_cannot_be_mutated(self):
        self.call("init")
        state = json.loads(self.fixture.state_path.read_text())
        state["tasks"][0]["verified_target"]["scope"]["anchor"] = "other-block"
        self.fixture.write_json(self.fixture.state_path, state)
        self.call("next", expect=2)
        self.fixture.state_path.unlink()
        self.call("init")
        self.fixture.plan["authorization_ref"] = "changed-authority"
        self.fixture.write_plan()
        self.call("next", expect=2)

    def test_bounded_repair_works_for_amendment_without_history_reset(self):
        self.call("init")
        key = "report_prose"
        self.call("begin", observation=self.fixture.preflight(key))
        self.call("fail", evidence="fixture://wrong-176", reason="stale payload simulated offline")
        bad_text = "1、按报表口径，回捞及新签176台"
        safe = self.fixture.preflight(key)
        safe.update(current_text=bad_text, selected_span_text="176", selected_span_end=16,
                    observed_inline_style_runs=[{"start": 0, "end": len(bad_text), "bold": False}],
                    observed_result_ref="fixture://audited-current-span")
        review = {"schema": "weekly-prose-bounded-repair.v1", "task_key": key,
                  "cause_changed": "explicit immutable per-task dispatcher",
                  "decision_ref": "fixture://fault-review", "audit_ref": "fixture://settled-audit",
                  "failed_route_key": self.fixture.task(key)["route_key"],
                  "failure_evidence": "fixture://wrong-176", "safe_state_ref": "fixture://safe-span",
                  "write_call_settled": True, "write_outcome_audited": True,
                  "safe_prose_observation": safe}
        self.call("bounded-repair", review=review)
        self.call("begin", observation=safe)
        self.call("record", observation=self.fixture.postcheck(key))
        state = json.loads(self.fixture.state_path.read_text())
        self.assertEqual(state["tasks"][0]["attempts"], 2)
        self.assertEqual(len(state["tasks"][0]["failure_history"]), 1)
        self.assertEqual(self.call("next")["current"]["task_key"], "support_update")


if __name__ == "__main__":
    unittest.main()
