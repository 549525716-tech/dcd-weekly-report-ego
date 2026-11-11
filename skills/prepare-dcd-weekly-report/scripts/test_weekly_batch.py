#!/usr/bin/env python3
"""Regression tests for the local weekly batch queue (stdlib only)."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from run_weekly_batch import BatchError, _check_observation


RUNNER = Path(__file__).with_name("run_weekly_batch.py")
SECTION_COUNTS = {"一、车源": 1, "二、商业化": 1, "三、今年未推广商家运营规划": 1, "四、后链路优秀商家案例分享": 1}


class WeeklyBatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.state = self.root / "run-state.json"
        self.plan_path = self.root / "plan.json"
        self._sources: list[Path] = []

    def tearDown(self):
        self.tmp.cleanup()

    def source(self, name: str, value: str | dict) -> Path:
        path = self.root / name
        if isinstance(value, dict):
            path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        else:
            path.write_text(value, encoding="utf-8")
        self._sources.append(path)
        return path

    def intent(self, task_key: str, recipe: str, source: Path, **extra):
        value = {
            "task_key": task_key,
            "recipe_id": recipe,
            "scope": {"url": "https://example.invalid/report", "week": "9月W1", "anchor": task_key},
            "source_file": source.name,  # exercise plan-relative resolution
            "expected_source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        }
        value.update(extra)
        return value

    def plan(self, tasks):
        self.plan_path.write_text(json.dumps({
            "schema": "weekly-batch.v1",
            "run_id": "synthetic-run",
            "run_identity": {
                "owner": "本人",
                "report_url": "https://example.invalid/report",
                "source_period": "8月W4",
                "target_period": "9月W1",
                "source_cutoff": "2026-08-28",
                "target_cutoff": "2026-09-04",
            },
            "required_task_keys": [t["task_key"] for t in tasks],
            "tasks": tasks,
        }, ensure_ascii=False), encoding="utf-8")

    def cli(self, *args, expect=0):
        result = subprocess.run([sys.executable, str(RUNNER), *map(str, args)], text=True, capture_output=True)
        if result.returncode != expect:
            self.fail(f"exit {result.returncode} != {expect}\nstdout={result.stdout}\nstderr={result.stderr}")
        try:
            return json.loads(result.stdout)
        except json.JSONDecodeError:
            self.fail(f"runner did not return JSON: {result.stdout!r}")

    def obs(self, name: str, value: dict):
        if value.get("task_key") in {"support_a", "support_b"}:
            value.setdefault("observed_owner_identity", {"owner": "本人", "cell": "C1"})
            value.setdefault("owner_identity_result_ref", "fixture://owner-row")
        path = self.root / name
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path

    def full_tasks(self):
        copy_src = self.source("copy.txt", "copy evidence\n")
        values_src = self.source("values.json", {"tables": {"report": {"values_tsv": "id\tvalue\n001\t100\n"}}})
        prose_src = self.source("prose.txt", "prose evidence\n")
        struct_src = self.source("structure.txt", "structure evidence\n")
        fmt_src = self.source("format.txt", "format evidence\n")
        support_a = self.source("support-a.json", {"tables": {"a": {"values_tsv": "S1\t甲\n"}}})
        support_b = self.source("support-b.json", {"tables": {"b": {"values_tsv": "S2\t乙\n"}}})
        copy_intent = self.intent("copy", "weekly_native_copy_v1", copy_src,
                                  expected_toc_prefix=["9月W1", "8月W4", "8月W3"], expected_target_heading_count=1,
                                  expected_source_unchanged=True, expected_section_counts=SECTION_COUNTS)
        values_intent = self.intent("report_values", "sheet_values_v1", values_src,
                                    payload_pointer="/tables/report", text_format="tsv", target_range="A1:B2",
                                    transport="session_explicit_paste")
        prose_intent = self.intent("report_prose", "prose_inline_v1", prose_src,
                                   expected_old_text="本周：旧", selected_span_text="旧", expected_selected_span="旧",
                                   selected_span_start=3, selected_span_end=4, replacement_text="新",
                                   expected_text="本周：新",
                                   expected_inline_style_runs=[{"start": 0, "end": 4, "bold": False}])
        struct_intent = self.intent("report_structure", "sheet_structure_v1", struct_src,
                                    menu_closed_before_selection=True, selected_row_interval=[2, 2],
                                    menu_row_interval=[2, 2], target_rows=[2, 2],
                                    expected_anchors={"new_title": "new", "owner": "本人", "next_history": "old"})
        fmt_intent = self.intent("report_style", "sheet_format_v1", fmt_src,
                                 source_range="A1:B2", target_range="D4:E5", planned_application="canvas_drag_release",
                                 expected_styles={"font": "Arial", "weight": "normal", "border": "thin", "wrap": "on", "row_height": "24"})
        def support(key, src, pointer):
            return self.intent(key, "sheet_values_v1", src, payload_pointer=pointer, text_format="tsv",
                               target_range="A1:B1", transport="session_explicit_paste",
                               owner_identity={"owner": "本人", "cell": "C1"})
        return [
            {"task_key": "copy", "stage": "copy", "route_key": "local/copy/rich", "intent": copy_intent},
            {"task_key": "report_values", "stage": "author", "route_key": "local/report/values", "intent": values_intent},
            {"task_key": "report_prose", "stage": "author", "route_key": "local/report/prose", "intent": prose_intent},
            {"task_key": "report_structure", "stage": "author", "route_key": "local/report/structure", "intent": struct_intent},
            {"task_key": "report_style", "stage": "author", "route_key": "local/report/style", "intent": fmt_intent},
            {"task_key": "support_a", "stage": "sync", "route_key": "local/support/a", "intent": support("support_a", support_a, "/tables/a")},
            {"task_key": "support_b", "stage": "sync", "route_key": "local/support/b", "intent": support("support_b", support_b, "/tables/b")},
        ]

    def test_full_sequence_copy_author_and_two_support_tasks(self):
        self.plan(self.full_tasks())
        self.assertEqual(self.cli("init", "--plan", self.plan_path, "--state", self.state)["status"], "INITIALIZED")
        copy_pre = self.obs("copy-pre.json", {"task_key": "copy", "observed_scope": {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "copy"}, "rich_feishu_record": True, "source_heading_start": "heading://source", "right_boundary_exclusion": True, "observed_toc_prefix": ["8月W4", "8月W3"], "target_heading_count": 0})
        # The copy preflight is allowed to use a source heading that is later
        # confirmed by its localized postcheck observation.
        copy_post = self.obs("copy-post.json", {"task_key": "copy", "observed_scope": {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "copy"}, "observed_result_ref": "ui://copy", "observed_result": {"ref": "ui://copy", "rich_feishu_record": True, "source_heading_start": "heading://source", "right_boundary_exclusion": True, "content_blocks": [{"type": "table"}]}, "observed_toc_prefix": ["9月W1", "8月W4", "8月W3"], "target_heading_count": 1, "source_unchanged": True, "section_counts": SECTION_COUNTS})
        self.cli("begin", "--state", self.state, "--observation", copy_pre)
        self.assertEqual(self.cli("next", "--state", self.state)["status"], "AUDIT_PENDING")
        self.cli("record", "--state", self.state, "--observation", copy_post)
        current = self.cli("next", "--state", self.state)["current"]
        self.assertEqual(current["task_key"], "report_values")
        values_scope = {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "report_values"}
        self.cli("begin", "--state", self.state, "--observation", self.obs("v-pre.json", {"task_key": "report_values", "observed_scope": values_scope, "clipboard_text": "id\tvalue\n001\t100\n"}))
        self.cli("record", "--state", self.state, "--observation", self.obs("v-post.json", {"task_key": "report_values", "observed_scope": values_scope, "observed_values": [["id", "value"], ["001", "100"]], "observed_result_ref": "ui://report-values"}))
        self.cli("begin", "--state", self.state, "--observation", self.obs("p-pre.json", {"task_key": "report_prose", "observed_scope": {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "report_prose"}, "current_text": "本周：旧", "selected_span_text": "旧", "selected_span_start": 3, "selected_span_end": 4}))
        self.cli("record", "--state", self.state, "--observation", self.obs("p-post.json", {"task_key": "report_prose", "observed_scope": {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "report_prose"}, "observed_text": "本周：新", "observed_inline_style_runs": [{"start": 0, "end": 4, "bold": False}], "observed_result_ref": "ui://prose"}))
        self._simple_structure(); self._simple_format()
        for key, pointer, values, source_name, route in [("support_a", "/tables/a", [["S1", "甲"]], "support-a", "support/a"), ("support_b", "/tables/b", [["S2", "乙"]], "support-b", "support/b")]:
            scope = {"url": "https://example.invalid/report", "week": "9月W1", "anchor": key}
            self.cli("begin", "--state", self.state, "--observation", self.obs(source_name + "-pre.json", {"task_key": key, "observed_scope": scope, "clipboard_text": "S1\t甲\n" if key == "support_a" else "S2\t乙\n"}))
            self.cli("record", "--state", self.state, "--observation", self.obs(source_name + "-post.json", {"task_key": key, "observed_scope": scope, "observed_values": values, "observed_result_ref": "ui://" + key}))
        self.assertEqual(self.cli("next", "--state", self.state)["status"], "READY_FOR_FINAL_QA")

    def test_sync_owner_binding_is_required_before_and_after_write(self):
        task = self.full_tasks()[-1]
        task["intent"]["target_range"] = "B14:J14"
        task["intent"]["owner_identity"] = {"owner": "测试负责人甲", "cell": "A14"}
        observed = {
            "task_key": task["task_key"],
            "observed_scope": task["intent"]["scope"],
            "observed_owner_identity": {"owner": "测试负责人甲", "cell": "A14"},
            "owner_identity_result_ref": "fixture://fresh-owner-row",
        }
        for phase in ("preflight", "postcheck"):
            with self.subTest(phase=phase):
                self.assertEqual(_check_observation(task, observed, phase)["phase"], phase)
                for bad_owner in ({"owner": "测试负责人乙", "cell": "A14"},
                                  {"owner": "测试负责人甲", "cell": "A5"}, None):
                    bad = dict(observed, observed_owner_identity=bad_owner)
                    with self.assertRaises(BatchError):
                        _check_observation(task, bad, phase)
                for missing in ("observed_owner_identity", "owner_identity_result_ref"):
                    bad = dict(observed)
                    del bad[missing]
                    with self.assertRaises(BatchError):
                        _check_observation(task, bad, phase)
                with self.assertRaises(BatchError):
                    _check_observation(task, dict(observed, owner_identity_result_ref=" "), phase)

        for identity in (None, {}, {"owner": "", "cell": "A14"},
                         {"owner": "测试负责人甲", "cell": "A5"},
                         {"owner": "测试负责人甲", "cell": "A0"}):
            task["intent"]["owner_identity"] = identity
            with self.subTest(identity=identity), self.assertRaises(BatchError):
                _check_observation(task, observed, "preflight")

        # Reproduces the incident: the numeric range can be correct for the
        # queued task while the actual owner on that row is someone else.
        task["intent"]["target_range"] = "B5:L5"
        task["intent"]["owner_identity"] = {"owner": "测试负责人甲", "cell": "A5"}
        wrong_person = dict(observed, observed_owner_identity={"owner": "测试负责人乙", "cell": "A5"})
        with self.assertRaises(BatchError):
            _check_observation(task, wrong_person, "preflight")

        # One correct name at the bottom must not authorize overwriting other
        # owners above it. Until row-by-row identities are supported, sync is
        # deliberately single-row only.
        task["intent"]["owner_identity"] = {"owner": "测试负责人甲", "cell": "A14"}
        for target_range in ("B5:J14", "B14:J15", "B15:J14"):
            task["intent"]["target_range"] = target_range
            for phase in ("preflight", "postcheck"):
                with self.subTest(target_range=target_range, phase=phase), self.assertRaises(BatchError):
                    _check_observation(task, observed, phase)

    def _simple_structure(self):
        scope = {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "report_structure"}
        self.cli("begin", "--state", self.state, "--observation", self.obs("s-pre.json", {"task_key": "report_structure", "observed_scope": scope, "menu_closed_before_selection": True, "selected_row_interval": [2, 2], "menu_row_interval": [2, 2], "target_rows": [2, 2]}))
        self.cli("record", "--state", self.state, "--observation", self.obs("s-post.json", {"task_key": "report_structure", "observed_scope": scope, "observed_anchors": {"new_title": "new", "owner": "本人", "next_history": "old"}, "observed_result_ref": "ui://structure"}))

    def _simple_format(self):
        scope = {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "report_style"}
        self.cli("begin", "--state", self.state, "--observation", self.obs("f-pre.json", {"task_key": "report_style", "observed_scope": scope}))
        styles = {"font": "Arial", "weight": "normal", "border": "thin", "wrap": "on", "row_height": "24"}
        # Frozen style fields are deliberately supplied in the plan after init
        # in the fixture below; this helper is only used with that fixture.
        self.cli("record", "--state", self.state, "--observation", self.obs("f-post.json", {"task_key": "report_style", "observed_scope": scope, "actual_application": "canvas_drag_release", "observed_styles": styles, "observed_result_ref": "ui://format"}))

    def test_pending_crash_resume_and_completed_not_redispatched(self):
        tasks = self.full_tasks()[:2]
        tasks[1]["intent"]["expected_styles"] = {}
        self.plan(tasks)
        self.cli("init", "--plan", self.plan_path, "--state", self.state)
        scope = {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "copy"}
        self.cli("begin", "--state", self.state, "--observation", self.obs("pre.json", {"task_key": "copy", "observed_scope": scope, "rich_feishu_record": True, "source_heading_start": "h", "right_boundary_exclusion": True, "observed_toc_prefix": ["8月W4", "8月W3"], "target_heading_count": 0}))
        self.assertEqual(self.cli("next", "--state", self.state)["status"], "AUDIT_PENDING")
        self.assertEqual(self.cli("begin", "--state", self.state, "--observation", self.obs("again.json", {"task_key": "copy", "observed_scope": scope, "rich_feishu_record": True, "source_heading_start": "h", "right_boundary_exclusion": True, "observed_toc_prefix": ["8月W4", "8月W3"], "target_heading_count": 0}), expect=2)["status"], "AUDIT_PENDING")
        review = self.obs("pending-review.json", {
            "task_key": "copy", "cause_changed": "controller changed",
            "decision_ref": "decision://pending", "audit_ref": "audit://pending",
            "failed_route_key": "local/copy/rich", "failure_evidence": "ui://none",
            "safe_state_ref": "ui://pending-audit", "write_call_settled": True,
            "write_outcome_audited": True,
            "safe_copy_observation": {"task_key": "copy", "observed_scope": scope,
                                      "rich_feishu_record": True, "source_heading_start": "h",
                                      "right_boundary_exclusion": True,
                                      "observed_toc_prefix": ["8月W4", "8月W3"],
                                      "target_heading_count": 0},
        })
        self.assertIn("failed", self.cli("recover", "--state", self.state, "--review", review, expect=2)["error"])

    def test_rejections_hashes_order_override_and_one_retry_cap(self):
        tasks = self.full_tasks()[:2]
        self.plan(tasks)
        self.cli("init", "--plan", self.plan_path, "--state", self.state)
        scope = {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "copy"}
        bad = self.obs("bad.json", {"task_key": "copy", "observed_scope": scope, "source_file": "evil", "rich_feishu_record": True, "source_heading_start": "h", "right_boundary_exclusion": True, "observed_toc_prefix": ["8月W4", "8月W3"], "target_heading_count": 0})
        self.cli("begin", "--state", self.state, "--observation", bad, expect=2)
        good = self.obs("good.json", {"task_key": "copy", "observed_scope": scope, "rich_feishu_record": True, "source_heading_start": "h", "right_boundary_exclusion": True, "observed_toc_prefix": ["8月W4", "8月W3"], "target_heading_count": 0})
        self.cli("begin", "--state", self.state, "--observation", good)
        self.cli("fail", "--state", self.state, "--evidence", "ui://ambiguous", "--reason", "ambiguous write")
        review = self.obs("review.json", {
            "task_key": "copy", "cause_changed": "clipboard channel was repaired",
            "decision_ref": "decision://1", "audit_ref": "audit://1",
            "failed_route_key": "local/copy/rich", "failure_evidence": "ui://ambiguous",
            "safe_state_ref": "ui://copy-absent", "write_call_settled": True,
            "write_outcome_audited": True,
            "safe_copy_observation": {"task_key": "copy", "observed_scope": scope,
                                      "rich_feishu_record": True, "source_heading_start": "h",
                                      "right_boundary_exclusion": True,
                                      "observed_toc_prefix": ["8月W4", "8月W3"],
                                      "target_heading_count": 0},
        })
        self.cli("recover", "--state", self.state, "--review", review)
        self.cli("begin", "--state", self.state, "--observation", good)
        self.cli("fail", "--state", self.state, "--evidence", "ui://again", "--reason", "still ambiguous")
        self.assertEqual(self.cli("recover", "--state", self.state, "--review", review, expect=2)["ok"], False)
        self.assertEqual(self.cli("next", "--state", self.state)["status"], "BLOCKED")
        self.plan_path.write_text(self.plan_path.read_text(encoding="utf-8") + "\n", encoding="utf-8")
        self.assertEqual(self.cli("next", "--state", self.state, expect=2)["ok"], False)

    def test_copy_wrong_location_blocks_author_and_source_change_fails_closed(self):
        tasks = self.full_tasks()[:2]
        self.plan(tasks)
        self.cli("init", "--plan", self.plan_path, "--state", self.state)
        scope = {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "copy"}
        pre = {"task_key": "copy", "observed_scope": scope, "rich_feishu_record": True, "source_heading_start": "h", "right_boundary_exclusion": True, "observed_toc_prefix": ["8月W4", "8月W3"], "target_heading_count": 0}
        self.cli("begin", "--state", self.state, "--observation", self.obs("pre.json", pre))
        wrong = {"task_key": "copy", "observed_scope": scope, "observed_result_ref": "ui://wrong", "observed_result": {"ref": "ui://wrong", "rich_feishu_record": True, "source_heading_start": "h", "right_boundary_exclusion": True, "content_blocks": [{"type": "table"}]}, "observed_toc_prefix": ["8月W4", "9月W1", "8月W3"], "target_heading_count": 1, "source_unchanged": True, "section_counts": SECTION_COUNTS}
        self.cli("record", "--state", self.state, "--observation", self.obs("wrong.json", wrong), expect=2)
        self.assertEqual(self.cli("next", "--state", self.state)["status"], "BLOCKED")
        correct = dict(wrong, observed_result_ref="ui://claimed-correct",
                       observed_toc_prefix=["9月W1", "8月W4", "8月W3"])
        self.assertIn("audited", self.cli(
            "record", "--state", self.state,
            "--observation", self.obs("claimed-correct.json", correct), expect=2
        )["error"])
        review = self.obs("wrong-copy-review.json", {
            "task_key": "copy", "cause_changed": "route renamed",
            "decision_ref": "decision://wrong-copy", "audit_ref": "audit://wrong-copy",
            "failed_route_key": "renamed/copy/route", "failure_evidence": "ui://wrong",
            "safe_state_ref": "ui://wrong-copy-audit", "write_call_settled": True,
            "write_outcome_audited": True,
        })
        self.assertIn("route", self.cli("recover", "--state", self.state, "--review", review, expect=2)["error"])
        self.assertEqual(self.cli("begin", "--state", self.state, "--observation", self.obs("author.json", {"task_key": "report_values", "observed_scope": {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "report_values"}, "clipboard_text": "id\tvalue\n001\t100\n"}), expect=2)["status"], "BLOCKED")
        correct.update({
            "reobservation_of_failure_evidence": "ui://wrong",
            "write_call_settled": True,
            "write_outcome_audited": True,
            "reobservation_audit_ref": "audit://fresh-copy-readback",
            "additional_write_performed": False,
        })
        self.assertTrue(self.cli(
            "record", "--state", self.state,
            "--observation", self.obs("audited-correct.json", correct)
        )["reobserved_after_failure"])
        # Change a source after initialization; even read-only next must fail.
        (self.root / "copy.txt").write_text("changed\n", encoding="utf-8")
        self.assertEqual(self.cli("next", "--state", self.state, expect=2)["ok"], False)

    def test_failed_task_can_be_readback_confirmed_without_recovery_write(self):
        tasks = self.full_tasks()[:2]
        self.plan(tasks)
        self.cli("init", "--plan", self.plan_path, "--state", self.state)
        scope = {"url": "https://example.invalid/report", "week": "9月W1", "anchor": "copy"}
        pre = {"task_key": "copy", "observed_scope": scope, "rich_feishu_record": True, "source_heading_start": "h", "right_boundary_exclusion": True, "observed_toc_prefix": ["8月W4", "8月W3"], "target_heading_count": 0}
        self.cli("begin", "--state", self.state, "--observation", self.obs("pre.json", pre))
        self.cli("fail", "--state", self.state, "--evidence", "ui://timeout", "--reason", "write result timed out")
        post = {"task_key": "copy", "observed_scope": scope, "observed_result_ref": "ui://reloaded", "observed_result": {"ref": "ui://reloaded", "rich_feishu_record": True, "source_heading_start": "h", "right_boundary_exclusion": True, "content_blocks": [{"type": "table"}]}, "observed_toc_prefix": ["9月W1", "8月W4", "8月W3"], "target_heading_count": 1, "source_unchanged": True, "section_counts": SECTION_COUNTS, "reobservation_of_failure_evidence": "ui://timeout", "write_call_settled": True, "write_outcome_audited": True, "reobservation_audit_ref": "audit://late-readback", "additional_write_performed": False}
        self.assertEqual(self.cli("record", "--state", self.state, "--observation", self.obs("post.json", post))["reobserved_after_failure"], True)
        state = json.loads(self.state.read_text(encoding="utf-8"))
        self.assertEqual(len(state["tasks"][0]["failure_history"]), 1)
        self.assertEqual(self.cli("next", "--state", self.state)["current"]["task_key"], "report_values")

    def test_invalid_task_key_freeze_and_stage_order_rejected(self):
        tasks = self.full_tasks()[:2]
        self.plan(tasks)
        data = json.loads(self.plan_path.read_text(encoding="utf-8"))
        data["required_task_keys"] = ["copy"]
        self.plan_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.cli("init", "--plan", self.plan_path, "--state", self.state, expect=2)["ok"], False)
        data["required_task_keys"] = ["copy", "report_values"]
        data["tasks"][1]["task_key"] = "copy"
        self.plan_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.cli("init", "--plan", self.plan_path, "--state", self.state, expect=2)["ok"], False)
        data["tasks"][1]["task_key"] = "report_values"
        data["tasks"][0], data["tasks"][1] = data["tasks"][1], data["tasks"][0]
        data["required_task_keys"] = ["report_values", "copy"]
        self.plan_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        self.assertEqual(self.cli("init", "--plan", self.plan_path, "--state", self.state, expect=2)["ok"], False)


if __name__ == "__main__":
    unittest.main()
