#!/usr/bin/env python3
"""Integration tests for copy-first staged weekly batches (stdlib only)."""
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

from run_weekly_batch import (
    BatchError,
    _emit,
    cmd_attach,
    cmd_begin,
    cmd_fail,
    cmd_init,
    cmd_next,
    cmd_record,
)


SECTIONS = {
    "一、车源": 1,
    "二、商业化": 1,
    "三、今年未推广商家运营规划": 1,
    "四、后链路优秀商家案例分享": 1,
}


class StagedWeeklyBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "state.json"
        self.bootstrap_path = self.root / "bootstrap.json"
        self.full_path = self.root / "full.json"
        self.copy_source = self._source("copy.txt", "copy source\n")
        self.author_workbook = self._source("author.xlsx", "frozen workbook bytes\n")
        self.author_source = self._source(
            "author.json", {
                "schema": "weekly-table-source.v1",
                "owner": "测试负责人",
                "cutoff": "2026-09-18",
                "source_file": str(self.author_workbook),
                "source_sha256": hashlib.sha256(self.author_workbook.read_bytes()).hexdigest(),
                "tables": {"report": {"values_tsv": "id\tvalue\n001\t100\n"}},
            }
        )
        self.sync_source = self._source(
            "sync.json", {"tables": {"support": {"values_tsv": "001\tdone\n"}}}
        )
        self.identity = {
            "owner": "测试负责人",
            "report_url": "https://example.invalid/weekly-report",
            "source_period": "9月W2",
            "target_period": "9月W3",
            "source_cutoff": "2026-09-11",
            "target_cutoff": "2026-09-18",
        }
        self.copy_task = self._copy_task()
        self.author_task = self._author_task()
        self.sync_task = self._sync_task()
        self._write_plans()

    def tearDown(self):
        self.tmp.cleanup()

    def _source(self, name: str, value: str | dict) -> Path:
        path = self.root / name
        text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        path.write_text(text, encoding="utf-8")
        return path

    @staticmethod
    def _hash(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def _base_intent(self, task_key: str, recipe: str, source: Path) -> dict:
        return {
            "task_key": task_key,
            "recipe_id": recipe,
            "scope": {
                "url": self.identity["report_url"],
                "week": self.identity["target_period"],
                "anchor": task_key,
            },
            "source_file": str(source),
            "expected_source_sha256": self._hash(source),
        }

    def _copy_task(self) -> dict:
        intent = self._base_intent("copy_week", "weekly_native_copy_v1", self.copy_source)
        intent.update(
            expected_toc_prefix=[self.identity["target_period"], self.identity["source_period"], "9月W1"],
            expected_target_heading_count=1,
            expected_source_unchanged=True,
            expected_section_counts=SECTIONS,
        )
        return {"task_key": "copy_week", "stage": "copy", "route_key": "browser/report/native-copy", "intent": intent}

    def _author_task(self) -> dict:
        intent = self._base_intent("author_values", "sheet_values_v1", self.author_source)
        intent.update(
            payload_pointer="/tables/report",
            text_format="tsv",
            target_range="A1:B2",
            transport="session_explicit_paste",
        )
        return {"task_key": "author_values", "stage": "author", "route_key": "browser/report/values", "intent": intent}

    def _sync_task(self) -> dict:
        intent = self._base_intent("sync_plan", "sheet_values_v1", self.sync_source)
        intent.update(
            payload_pointer="/tables/support",
            text_format="tsv",
            target_range="B1:C1",
            transport="session_explicit_paste",
            owner_identity={"owner": self.identity["owner"], "cell": "A1"},
        )
        return {"task_key": "sync_plan", "stage": "sync", "route_key": "browser/support/values", "intent": intent}

    def _write_json(self, path: Path, value: dict) -> None:
        path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True), encoding="utf-8")

    def _write_plans(self, full: dict | None = None) -> None:
        bootstrap = {
            "schema": "weekly-batch-bootstrap.v1",
            "run_id": "2026-09-W3/test-owner/test-doc",
            "run_identity": copy.deepcopy(self.identity),
            "required_task_keys": ["copy_week"],
            "tasks": [copy.deepcopy(self.copy_task)],
        }
        complete = full or {
            "schema": "weekly-batch.v1",
            "run_id": bootstrap["run_id"],
            "run_identity": copy.deepcopy(self.identity),
            "required_task_keys": ["copy_week", "author_values", "sync_plan"],
            "tasks": [copy.deepcopy(self.copy_task), copy.deepcopy(self.author_task), copy.deepcopy(self.sync_task)],
        }
        self._write_json(self.bootstrap_path, bootstrap)
        self._write_json(self.full_path, complete)

    def _obs(self, name: str, value: dict) -> str:
        path = self.root / name
        self._write_json(path, value)
        return str(path)

    def _call(self, function, expect: int = 0, **kwargs) -> dict:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            try:
                code = function(argparse.Namespace(**kwargs))
            except (BatchError, OSError, ValueError, KeyError, TypeError) as exc:
                code = _emit({"ok": False, "error": str(exc)}, 2)
        self.assertEqual(code, expect, output.getvalue())
        return json.loads(output.getvalue())

    def _init_bootstrap(self) -> None:
        result = self._call(cmd_init, plan=str(self.bootstrap_path), state=str(self.state))
        self.assertEqual(result["plan_variant"], "copy_bootstrap")

    def _same_data_plans(self) -> dict:
        replay = {"mode": "same_data", "authorization_ref": "user://explicit-same-data-test-copy"}
        self.identity["source_cutoff"] = self.identity["target_cutoff"]
        self._write_plans()
        for path in (self.bootstrap_path, self.full_path):
            plan = json.loads(path.read_text(encoding="utf-8"))
            plan["replay"] = copy.deepcopy(replay)
            self._write_json(path, plan)
        return replay

    def test_authorized_same_data_bootstrap_attach_preserves_business_cutoff(self):
        replay = self._same_data_plans()
        self._init_bootstrap()
        self._complete_copy()
        self.assertEqual(self._call(cmd_next, state=str(self.state))["status"], "WAIT_FOR_DATA")
        self.assertEqual(self._attach()["status"], "DATA_ATTACHED")
        current = self._call(cmd_next, state=str(self.state))["current"]
        self.assertEqual(current["task_key"], "author_values")
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["run_identity"]["target_cutoff"], "2026-09-18")
        self.assertEqual(state["run_identity"]["source_cutoff"], "2026-09-18")
        self.assertEqual(state["replay"], replay)
        self.assertEqual(state["tasks"][0]["attempts"], 1)

    def test_authorized_same_data_full_initialization(self):
        self._same_data_plans()
        result = self._call(cmd_init, plan=str(self.full_path), state=str(self.state))
        self.assertEqual(result["plan_variant"], "full_v1")
        self.assertEqual(self._call(cmd_next, state=str(self.state))["current"]["task_key"], "copy_week")

    def test_same_cutoff_without_replay_remains_rejected(self):
        self.identity["source_cutoff"] = self.identity["target_cutoff"]
        self._write_plans()
        for path in (self.bootstrap_path, self.full_path):
            with self.subTest(path=path.name):
                result = self._call(cmd_init, expect=2, plan=str(path), state=str(self.state))
                self.assertIn("earlier than target_cutoff", result["error"])
                self.assertFalse(self.state.exists())

    def test_replay_rejects_missing_or_invalid_explicit_authority(self):
        self._same_data_plans()
        original = json.loads(self.bootstrap_path.read_text(encoding="utf-8"))
        for replay in ({}, {"mode": "same_data"}, {"mode": "same_data", "authorization_ref": " "},
                       {"mode": "same_data", "authorization_ref": True},
                       {"mode": "other", "authorization_ref": "user://test"},
                       {"mode": "same_data", "authorization_ref": "user://test", "bypass": True}):
            with self.subTest(replay=replay):
                plan = copy.deepcopy(original)
                plan["replay"] = replay
                self._write_json(self.bootstrap_path, plan)
                result = self._call(cmd_init, expect=2, plan=str(self.bootstrap_path), state=str(self.state))
                self.assertIn("replay requires exactly", result["error"])
                self.assertFalse(self.state.exists())

    def test_replay_rejects_unequal_cutoffs_and_same_period(self):
        self._same_data_plans()
        original = json.loads(self.full_path.read_text(encoding="utf-8"))
        for source_cutoff in ("2026-09-11", "2026-09-25"):
            with self.subTest(source_cutoff=source_cutoff):
                plan = copy.deepcopy(original)
                plan["run_identity"]["source_cutoff"] = source_cutoff
                self._write_json(self.full_path, plan)
                result = self._call(cmd_init, expect=2, plan=str(self.full_path), state=str(self.state))
                self.assertIn("identical source_cutoff", result["error"])
        plan = copy.deepcopy(original)
        plan["run_identity"]["source_period"] = plan["run_identity"]["target_period"]
        self._write_json(self.full_path, plan)
        result = self._call(cmd_init, expect=2, plan=str(self.full_path), state=str(self.state))
        self.assertIn("distinct source_period", result["error"])

    def test_replay_does_not_waive_manifest_business_cutoff(self):
        self._same_data_plans()
        source = json.loads(self.author_source.read_text(encoding="utf-8"))
        source["cutoff"] = "2026-09-25"
        self._write_json(self.author_source, source)
        plan = json.loads(self.full_path.read_text(encoding="utf-8"))
        plan["tasks"][1]["intent"]["expected_source_sha256"] = self._hash(self.author_source)
        self._write_json(self.full_path, plan)
        result = self._call(cmd_init, expect=2, plan=str(self.full_path), state=str(self.state))
        self.assertIn("weekly-table-source cutoff", result["error"])

    def test_replay_attach_and_resume_reject_changed_authority(self):
        self._same_data_plans()
        self._init_bootstrap()
        self._complete_copy()
        original = json.loads(self.full_path.read_text(encoding="utf-8"))
        plan = copy.deepcopy(original)
        plan["replay"]["authorization_ref"] = "user://different-test"
        self._write_json(self.full_path, plan)
        self.assertIn("replay authorization", self._attach(expect=2)["error"])
        self._write_json(self.full_path, original)
        self._attach()
        state = json.loads(self.state.read_text(encoding="utf-8"))
        state["replay"]["authorization_ref"] = "user://different-test"
        self._write_json(self.state, state)
        self.assertIn("state run identity", self._call(cmd_next, expect=2, state=str(self.state))["error"])

    def _copy_pre(self) -> dict:
        return {
            "task_key": "copy_week",
            "observed_scope": self.copy_task["intent"]["scope"],
            "rich_feishu_record": True,
            "source_heading_start": "heading://source",
            "right_boundary_exclusion": True,
            "observed_toc_prefix": [self.identity["source_period"], "9月W1"],
            "target_heading_count": 0,
        }

    def _copy_post(self) -> dict:
        return {
            "task_key": "copy_week",
            "observed_scope": self.copy_task["intent"]["scope"],
            "observed_result_ref": "ui://copy-readback",
            "observed_result": {
                "ref": "ui://copy-readback",
                "rich_feishu_record": True,
                "source_heading_start": "heading://source",
                "right_boundary_exclusion": True,
                "content_blocks": [{"type": "table"}],
            },
            "observed_toc_prefix": [self.identity["target_period"], self.identity["source_period"], "9月W1"],
            "target_heading_count": 1,
            "source_unchanged": True,
            "section_counts": SECTIONS,
        }

    def _complete_copy(self) -> None:
        self._call(cmd_begin, state=str(self.state), observation=self._obs("copy-pre.json", self._copy_pre()))
        self._call(cmd_record, state=str(self.state), observation=self._obs("copy-post.json", self._copy_post()))

    def _attach(self, expect: int = 0) -> dict:
        return self._call(cmd_attach, expect=expect, state=str(self.state), plan=str(self.full_path))

    def _complete_author(self) -> None:
        scope = self.author_task["intent"]["scope"]
        self._call(cmd_begin, state=str(self.state), observation=self._obs("author-pre.json", {
            "task_key": "author_values", "observed_scope": scope, "clipboard_text": "id\tvalue\n001\t100\n"
        }))
        self._call(cmd_record, state=str(self.state), observation=self._obs("author-post.json", {
            "task_key": "author_values", "observed_scope": scope,
            "observed_values": [["id", "value"], ["001", "100"]], "observed_result_ref": "ui://author"
        }))

    def _complete_sync(self) -> None:
        scope = self.sync_task["intent"]["scope"]
        owner = self.sync_task["intent"]["owner_identity"]
        common = {"task_key": "sync_plan", "observed_scope": scope,
                  "observed_owner_identity": owner, "owner_identity_result_ref": "ui://owner-row"}
        self._call(cmd_begin, state=str(self.state), observation=self._obs("sync-pre.json", {
            **common, "clipboard_text": "001\tdone\n"
        }))
        self._call(cmd_record, state=str(self.state), observation=self._obs("sync-post.json", {
            **common, "observed_values": [["001", "done"]],
            "observed_result_ref": "ui://sync"
        }))

    def test_normal_staged_flow_joins_same_run_without_recopy(self):
        self._init_bootstrap()
        self._complete_copy()
        waiting = self._call(cmd_next, state=str(self.state))
        self.assertEqual(waiting["status"], "WAIT_FOR_DATA")
        self.assertEqual(
            self._call(cmd_begin, expect=2, state=str(self.state), observation=self._obs("premature-author.json", {
                "task_key": "author_values", "observed_scope": self.author_task["intent"]["scope"],
                "clipboard_text": "id\tvalue\n001\t100\n"
            }))["status"],
            "WAIT_FOR_DATA",
        )
        copy_checkpoint = copy.deepcopy(json.loads(self.state.read_text(encoding="utf-8"))["tasks"][0])

        attached = self._attach()
        self.assertEqual(attached["status"], "DATA_ATTACHED")
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["tasks"][0], copy_checkpoint)
        self.assertEqual(self._call(cmd_next, state=str(self.state))["current"]["task_key"], "author_values")
        self._complete_author()
        self._complete_sync()
        self.assertEqual(self._call(cmd_next, state=str(self.state))["status"], "READY_FOR_FINAL_QA")

    def test_attach_rejects_outstanding_pending_and_failed_copy(self):
        self._init_bootstrap()
        self.assertEqual(self._attach(expect=2)["status"], "COPY_NOT_COMPLETE")
        self._call(cmd_begin, state=str(self.state), observation=self._obs("pending-pre.json", self._copy_pre()))
        self.assertEqual(self._attach(expect=2)["status"], "COPY_NOT_COMPLETE")
        self._call(cmd_fail, state=str(self.state), evidence="ui://copy-timeout", reason="copy uncertain")
        self.assertEqual(self._attach(expect=2)["status"], "COPY_NOT_COMPLETE")

    def test_hash_tamper_and_unfinished_inputs_fail_closed_without_losing_copy(self):
        self._init_bootstrap()
        self._complete_copy()
        bootstrap_bytes = self.bootstrap_path.read_bytes()
        self.bootstrap_path.write_bytes(bootstrap_bytes + b"\n")
        self.assertIn("bootstrap plan hash", self._call(cmd_next, expect=2, state=str(self.state))["error"])
        self.bootstrap_path.write_bytes(bootstrap_bytes)
        self.assertEqual(self._call(cmd_next, state=str(self.state))["status"], "WAIT_FOR_DATA")

        author_bytes = self.author_source.read_bytes()
        self.author_source.write_bytes(author_bytes + b"tamper")
        self.assertIn("author_values source_file SHA-256", self._attach(expect=2)["error"])
        self.author_source.write_bytes(author_bytes)
        self.assertEqual(self._call(cmd_next, state=str(self.state))["status"], "WAIT_FOR_DATA")
        self._attach()

        workbook_bytes = self.author_workbook.read_bytes()
        self.author_workbook.write_bytes(workbook_bytes + b"stale")
        self.assertIn("workbook hash", self._call(cmd_next, expect=2, state=str(self.state))["error"])
        self.author_workbook.write_bytes(workbook_bytes)
        self.assertEqual(self._call(cmd_next, state=str(self.state))["current"]["task_key"], "author_values")

        full_bytes = self.full_path.read_bytes()
        self.full_path.write_bytes(full_bytes + b"\n")
        self.assertIn("attached plan hash", self._call(cmd_next, expect=2, state=str(self.state))["error"])

    def test_attach_rejects_mismatched_owner_week_document_run_and_copy(self):
        self._init_bootstrap()
        self._complete_copy()
        original = json.loads(self.full_path.read_text(encoding="utf-8"))
        mutations = []
        owner = copy.deepcopy(original); owner["run_identity"]["owner"] = "另一负责人"; mutations.append(owner)
        document = copy.deepcopy(original); document["run_identity"]["report_url"] = "https://example.invalid/other"; mutations.append(document)
        week = copy.deepcopy(original); week["run_identity"]["target_period"] = "9月W4"; mutations.append(week)
        cutoff = copy.deepcopy(original); cutoff["run_identity"]["target_cutoff"] = "2026-09-25"; mutations.append(cutoff)
        run = copy.deepcopy(original); run["run_id"] = "another-run"; mutations.append(run)
        copy_changed = copy.deepcopy(original); copy_changed["tasks"][0]["route_key"] = "browser/report/another-copy"; mutations.append(copy_changed)
        for index, changed in enumerate(mutations):
            with self.subTest(case=index):
                self._write_json(self.full_path, changed)
                self.assertFalse(self._attach(expect=2)["ok"])
                self.assertEqual(self._call(cmd_next, state=str(self.state))["status"], "WAIT_FOR_DATA")
        self._write_json(self.full_path, original)
        self.assertEqual(self._attach()["status"], "DATA_ATTACHED")

    def test_attach_binds_author_document_week_and_sync_owner(self):
        self._init_bootstrap()
        self._complete_copy()
        original = json.loads(self.full_path.read_text(encoding="utf-8"))
        wrong_author_doc = copy.deepcopy(original)
        wrong_author_doc["tasks"][1]["intent"]["scope"]["url"] = "https://example.invalid/other-report"
        wrong_author_week = copy.deepcopy(original)
        wrong_author_week["tasks"][1]["intent"]["scope"]["week"] = "9月W4"
        wrong_sync_owner = copy.deepcopy(original)
        wrong_sync_owner["tasks"][2]["intent"]["owner_identity"]["owner"] = "另一负责人"
        wrong_sync_row = copy.deepcopy(original)
        wrong_sync_row["tasks"][2]["intent"]["owner_identity"]["cell"] = "A2"
        for changed, expected in (
            (wrong_author_doc, "scope.url"),
            (wrong_author_week, "scope.week"),
            (wrong_sync_owner, "owner differs"),
            (wrong_sync_row, "single target row"),
        ):
            with self.subTest(expected=expected):
                self._write_json(self.full_path, changed)
                self.assertIn(expected, self._attach(expect=2)["error"])
                self.assertEqual(self._call(cmd_next, state=str(self.state))["status"], "WAIT_FOR_DATA")
        self._write_json(self.full_path, original)
        self.assertEqual(self._attach()["status"], "DATA_ATTACHED")

    def test_attach_binds_recognized_weekly_table_source_owner_and_cutoff(self):
        self._init_bootstrap()
        self._complete_copy()
        source = json.loads(self.author_source.read_text(encoding="utf-8"))
        for field, value, expected in (
            ("owner", "另一负责人", "weekly-table-source owner"),
            ("cutoff", "2026-09-17", "weekly-table-source cutoff"),
        ):
            with self.subTest(field=field):
                changed_source = copy.deepcopy(source)
                changed_source[field] = value
                self._write_json(self.author_source, changed_source)
                plan = json.loads(self.full_path.read_text(encoding="utf-8"))
                plan["tasks"][1]["intent"]["expected_source_sha256"] = self._hash(self.author_source)
                self._write_json(self.full_path, plan)
                self.assertIn(expected, self._attach(expect=2)["error"])
        self._write_json(self.author_source, source)

    def test_repeat_attach_is_rejected_after_first_seal(self):
        self._init_bootstrap()
        self._complete_copy()
        self._attach()
        result = self._attach(expect=2)
        self.assertIn("already attached", result["error"])
        self.assertEqual(self._call(cmd_next, state=str(self.state))["current"]["task_key"], "author_values")

    def test_attach_preserves_copy_observations_attempts_and_failure_history(self):
        self._init_bootstrap()
        self._call(cmd_begin, state=str(self.state), observation=self._obs("history-pre.json", self._copy_pre()))
        self._call(cmd_fail, state=str(self.state), evidence="ui://late-result", reason="copy result was initially uncertain")
        audited_post = self._copy_post()
        audited_post.update({
            "reobservation_of_failure_evidence": "ui://late-result",
            "write_call_settled": True,
            "write_outcome_audited": True,
            "reobservation_audit_ref": "audit://late-copy-result",
            "additional_write_performed": False,
        })
        self._call(cmd_record, state=str(self.state), observation=self._obs("history-post.json", audited_post))
        checkpoint = copy.deepcopy(json.loads(self.state.read_text(encoding="utf-8"))["tasks"][0])
        self.assertEqual(checkpoint["attempts"], 1)
        self.assertEqual(len(checkpoint["failure_history"]), 1)
        self._attach()
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["tasks"][0], checkpoint)

    def test_data_failure_resume_keeps_completed_copy_checkpoint(self):
        self._init_bootstrap()
        self._complete_copy()
        self._attach()
        checkpoint = copy.deepcopy(json.loads(self.state.read_text(encoding="utf-8"))["tasks"][0])
        scope = self.author_task["intent"]["scope"]
        self._call(cmd_begin, state=str(self.state), observation=self._obs("resume-pre.json", {
            "task_key": "author_values", "observed_scope": scope, "clipboard_text": "id\tvalue\n001\t100\n"
        }))
        self.assertEqual(self._call(cmd_next, state=str(self.state))["status"], "AUDIT_PENDING")
        self._call(cmd_fail, state=str(self.state), evidence="ui://author-timeout", reason="author result uncertain")
        self.assertEqual(self._call(cmd_next, state=str(self.state))["status"], "BLOCKED")
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(state["tasks"][0], checkpoint)

        # A fresh readback can close the failed task without re-copying or a new write.
        self._call(cmd_record, state=str(self.state), observation=self._obs("resume-post.json", {
            "task_key": "author_values", "observed_scope": scope,
            "observed_values": [["id", "value"], ["001", "100"]], "observed_result_ref": "ui://author-reloaded",
            "reobservation_of_failure_evidence": "ui://author-timeout",
            "write_call_settled": True, "write_outcome_audited": True,
            "reobservation_audit_ref": "audit://author-late-readback",
            "additional_write_performed": False,
        }))
        self.assertEqual(self._call(cmd_next, state=str(self.state))["current"]["task_key"], "sync_plan")
        self.assertEqual(json.loads(self.state.read_text(encoding="utf-8"))["tasks"][0], checkpoint)

    def test_full_v1_init_requires_run_identity(self):
        legacy = json.loads(self.full_path.read_text(encoding="utf-8"))
        legacy.pop("run_identity")
        self._write_json(self.full_path, legacy)
        result = self._call(cmd_init, expect=2, plan=str(self.full_path), state=str(self.state))
        self.assertIn("run_identity", result["error"])

    def test_full_v1_init_binds_author_scope_sync_owner_and_source_identity(self):
        original_plan = json.loads(self.full_path.read_text(encoding="utf-8"))
        original_source = json.loads(self.author_source.read_text(encoding="utf-8"))
        cases = []
        wrong_doc = copy.deepcopy(original_plan)
        wrong_doc["tasks"][1]["intent"]["scope"]["url"] = "https://example.invalid/wrong-report"
        cases.append((wrong_doc, "scope.url"))
        wrong_week = copy.deepcopy(original_plan)
        wrong_week["tasks"][1]["intent"]["scope"]["week"] = "9月W4"
        cases.append((wrong_week, "scope.week"))
        wrong_owner = copy.deepcopy(original_plan)
        wrong_owner["tasks"][2]["intent"]["owner_identity"]["owner"] = "另一负责人"
        cases.append((wrong_owner, "owner differs"))

        for index, (changed, expected) in enumerate(cases):
            with self.subTest(expected=expected):
                plan_path = self.root / f"full-invalid-{index}.json"
                state_path = self.root / f"full-invalid-{index}-state.json"
                self._write_json(plan_path, changed)
                self.assertIn(expected, self._call(
                    cmd_init, expect=2, plan=str(plan_path), state=str(state_path)
                )["error"])

        stale_source = copy.deepcopy(original_source)
        stale_source["owner"] = "另一负责人"
        self._write_json(self.author_source, stale_source)
        stale_plan = copy.deepcopy(original_plan)
        stale_plan["tasks"][1]["intent"]["expected_source_sha256"] = self._hash(self.author_source)
        stale_plan_path = self.root / "full-stale-source.json"
        stale_state_path = self.root / "full-stale-source-state.json"
        self._write_json(stale_plan_path, stale_plan)
        self.assertIn("weekly-table-source owner", self._call(
            cmd_init, expect=2, plan=str(stale_plan_path), state=str(stale_state_path)
        )["error"])
        self._write_json(self.author_source, original_source)


if __name__ == "__main__":
    unittest.main()
