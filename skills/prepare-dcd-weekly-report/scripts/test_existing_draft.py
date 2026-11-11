"""Synthetic existing-draft consistency and safety regressions; not live proof."""
import copy
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import run_weekly_batch as batch
from test_update_batch import UpdateBatchFixture
from test_update_runtime import request_for
from weekly_execution_runtime import Runtime, RuntimeError_
from plan_weekly_run import plan, POLICY


class DraftFixture(UpdateBatchFixture):
    def __init__(self, root):
        super().__init__(root)
        self.plan["mode"] = "existing_draft"
        del self.plan["prior_acceptance_ref"]
        sheet = self.task("support_update")
        sheet["stage"] = "author"
        del sheet["intent"]["owner_identity"]
        structure = self.make_task("cleanup", "author", "sheet_structure_v1")
        structure["intent"].update(operation="delete_surplus_rows", target_rows=[4, 5],
            target_sheet="detail-table", target_range="A4:C5", expected_anchors={
                "target_heading": self.identity["target_period"], "owner": self.identity["owner"],
                "next_history": "2026-10-W1"})
        structure["verified_target"].update(sheet="detail-table", range="A4:C5")
        self.plan["tasks"].append(structure)
        self.plan["required_task_keys"].append("cleanup")
        self.evidence_path = self.root / "actual-draft-observation.json"
        self.evidence = {
            "schema": "weekly-existing-draft-preflight.v1", "run_identity": self.identity,
            "template_id": "weekly-2026-10-v2", "observation_ref": "fixture://actual-current-observation",
            "observed_target_heading_count": 1,
            "observed_toc_prefix": [self.identity["target_period"], "2026-10-W1"],
            "target_heading_block_id": "current-heading", "history_heading_block_id": "history-heading",
            "section_counts": dict.fromkeys(["一、车源进度", "二、商业化进度", "三、独立付费专项", "四、后链路优秀商家案例分享"], 1),
            "source_observation_refs": ["fixture://actual-source-review"],
            "editable_targets": [{"task_key": t["task_key"], "anchor": t["intent"]["scope"]["anchor"],
                "section_index": 1, "block_id": "block-" + t["task_key"],
                "observation_ref": "fixture://actual-target/" + t["task_key"],
                "range": t["intent"].get("target_range")} for t in self.plan["tasks"]],
            "protected_snapshot": {"user_month_targets": [100], "vehicle_daily_average": [2],
                "independent_paid_section": "unchanged independent", "post_link_section": "unchanged postlink"}}
        self.save_evidence()

    def save_evidence(self):
        self.write_json(self.evidence_path, self.evidence)
        self.plan["draft_preflight"] = {"evidence_file": str(self.evidence_path),
            "expected_sha256": hashlib.sha256(self.evidence_path.read_bytes()).hexdigest()}
        self.write_plan()

    def common_observation(self, key):
        result = super().common_observation(key)
        result.update(observed_draft_context=batch._draft_context(self.evidence),
                      draft_context_result_ref="fixture://fresh-draft-boundary")
        return result

    def preflight(self, key):
        if key != "cleanup":
            return super().preflight(key)
        result = self.common_observation(key)
        result.update(menu_closed_before_selection=True, selected_row_interval=[4, 5],
                      menu_row_interval=[4, 5], target_rows=[4, 5])
        return result

    def postcheck(self, key):
        if key != "cleanup":
            return super().postcheck(key)
        result = self.common_observation(key)
        result.update(observed_anchors=copy.deepcopy(self.task(key)["intent"]["expected_anchors"]),
                      observed_result_ref="fixture://actual-cleanup-result")
        return result

    def request(self):
        request = request_for(self)
        request["draft_preflight"] = copy.deepcopy(self.plan["draft_preflight"])
        return request


class ExistingDraftTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.f = DraftFixture(Path(self.temp.name))

    def tearDown(self):
        self.temp.cleanup()

    def call(self, command, expect=0, **kw):
        code, result = self.f.call(command, **kw)
        self.assertEqual(code, expect, result)
        return result

    def test_author_values_structure_complete_without_copy_or_acceptance(self):
        self.call("init")
        for key in self.f.plan["required_task_keys"]:
            self.call("begin", observation=self.f.preflight(key))
            self.call("record", observation=self.f.postcheck(key))
        self.assertEqual(self.call("next")["status"], "READY_FOR_FINAL_QA")
        state = json.loads(self.f.state_path.read_text())
        self.assertTrue(state["not_verified"])
        self.assertNotIn("prior_acceptance_ref", state)
        self.assertTrue(all(t["stage"] == "author" and t["attempts"] == 1 for t in state["tasks"]))
        self.call("init", expect=2)

    def test_duplicate_missing_wrong_period_version_boundary_and_sources_rejected(self):
        baseline = copy.deepcopy(self.f.evidence)
        cases = [("observed_target_heading_count", 0), ("observed_target_heading_count", 2),
            ("observed_target_heading_count", True), ("template_id", "weekly-legacy-v1"),
            ("observed_toc_prefix", ["WRONG", "history"]), ("section_counts", {}),
            ("source_observation_refs", []), ("protected_snapshot", {}),
            ("history_heading_block_id", "current-heading")]
        for field, value in cases:
            with self.subTest(field=field, value=value):
                self.f.evidence = dict(copy.deepcopy(baseline), **{field: value})
                self.f.save_evidence()
                self.call("init", expect=2)

    def test_protected_section_and_wrong_anchor_range_rejected(self):
        baseline = copy.deepcopy(self.f.evidence)
        for field, value in [("section_index", 3), ("section_index", 4), ("section_index", True),
                             ("block_id", "history-heading"), ("anchor", "other"), ("range", "A1:B3")]:
            with self.subTest(field=field):
                self.f.evidence = copy.deepcopy(baseline)
                self.f.evidence["editable_targets"][0][field] = value
                self.f.save_evidence()
                self.call("init", expect=2)

    def test_fake_acceptance_copy_sync_or_style_rejected(self):
        baseline = copy.deepcopy(self.f.plan)
        self.f.plan["prior_acceptance_ref"] = "fixture://fake-pass"
        self.f.write_plan()
        self.call("init", expect=2)
        for stage, recipe in [("copy", "weekly_native_copy_v1"), ("sync", "sheet_values_v1"), ("author", "sheet_format_v1")]:
            self.f.plan = copy.deepcopy(baseline)
            self.f.plan["tasks"][0]["stage"] = stage
            self.f.plan["tasks"][0]["intent"]["recipe_id"] = recipe
            self.f.write_plan()
            self.call("init", expect=2)

    def test_structure_header_or_insertion_rejected(self):
        baseline = copy.deepcopy(self.f.plan)
        for change in [{"operation": "insert_rows"}, {"target_rows": [1, 2]}, {"target_rows": [4, 6]}]:
            self.f.plan = copy.deepcopy(baseline)
            self.f.task("cleanup")["intent"].update(change)
            self.f.write_plan()
            self.call("init", expect=2)

    def test_evidence_tamper_after_init_fail_closed(self):
        self.call("init")
        self.f.evidence["observation_ref"] = "fixture://changed"
        self.f.write_json(self.f.evidence_path, self.f.evidence)
        self.call("next", expect=2)

    def test_nonempty_file_is_not_evidence(self):
        self.f.write_json(self.f.evidence_path, {"looks_nonempty": True})
        self.f.plan["draft_preflight"]["expected_sha256"] = hashlib.sha256(self.f.evidence_path.read_bytes()).hexdigest()
        self.f.write_plan()
        self.call("init", expect=2)

    def test_fresh_context_required_before_and_after(self):
        self.call("init")
        pre = self.f.preflight("report_prose")
        del pre["observed_draft_context"]
        self.call("begin", expect=2, observation=pre)
        # A rejected preflight is recorded as failure by the normal queue.
        state = json.loads(self.f.state_path.read_text())
        self.assertEqual(state["tasks"][0]["attempts"], 0)

    def test_missing_postcheck_context_cannot_finish(self):
        self.call("init")
        self.call("begin", observation=self.f.preflight("report_prose"))
        post = self.f.postcheck("report_prose")
        del post["observed_draft_context"]
        self.call("record", expect=2, observation=post)
        self.assertNotEqual(self.call("next")["status"], "READY_FOR_FINAL_QA")

    def test_real_heading_suffix_update_and_actual_section_four_name(self):
        old = "10月W2-时间进度:12%（10/15）"
        new = "10月W2-时间进度:29%（9/31）"
        self.f.evidence["observed_toc_prefix"] = [old, "10月W1-时间进度:1%（1/31）"]
        sections = self.f.evidence["section_counts"]
        sections["四、优秀商家案例"] = sections.pop("四、后链路优秀商家案例分享")
        heading = self.f.task("report_prose")["intent"]
        start = old.index(":") + 1
        heading.update(expected_old_text=old, expected_text=new,
            expected_selected_span=old[start:], selected_span_text=old[start:],
            selected_span_start=start, selected_span_end=len(old), replacement_text=new[start:],
            expected_inline_style_runs=[{"start":0,"end":len(new),"bold":True}])
        target = self.f.evidence["editable_targets"][0]
        target.update(section_index=0, block_id="current-heading")
        self.f.save_evidence()
        self.call("init")
        self.call("begin", observation=self.f.preflight("report_prose"))
        post = self.f.postcheck("report_prose")
        post["observed_draft_context"]["observed_target_heading"] = new
        self.call("record", observation=post)
        state = self.call("next")
        self.assertEqual(state["current"]["draft_context"]["preflight"]["observed_target_heading"], new)
        pre = self.f.preflight("support_update")
        pre["observed_draft_context"]["observed_target_heading"] = new
        self.call("begin", observation=pre)

    def test_duplicate_same_period_with_different_heading_suffix_rejected(self):
        self.f.evidence["observed_toc_prefix"] = ["10月W2-时间进度:12%", "10月W2-时间进度:29%"]
        self.f.save_evidence()
        self.call("init", expect=2)

    def runtime(self):
        self.call("init")
        request = self.f.root / "request.json"
        self.f.write_json(request, self.f.request())
        return Runtime(self.f.state_path, request), request

    def test_runtime_current_authorization_and_one_use_ticket(self):
        runtime, _ = self.runtime()
        token = runtime.begin(self.f.preflight("report_prose"))["ticket"]
        self.assertEqual(runtime.claim(token)["status"], "DISPATCH_ONCE")
        with self.assertRaises(RuntimeError_):
            runtime.claim(token)
        runtime.record(self.f.postcheck("report_prose"))
        self.assertEqual(runtime.inspect()["current"]["task_key"], "support_update")

    def test_changed_authority_or_draft_reference_blocks_runtime(self):
        runtime, path = self.runtime()
        request = self.f.request()
        request["draft_preflight"]["expected_sha256"] = "0" * 64
        self.f.write_json(path, request)
        with self.assertRaises(RuntimeError_):
            runtime.inspect()

    def test_rebind_explicitly_unsupported(self):
        runtime, _ = self.runtime()
        with self.assertRaisesRegex(RuntimeError_, "existing_draft rebind is unsupported"):
            runtime.rebind({})

    def test_actual_installed_js_python_sender_bridge(self):
        # Structure remains its gated native route; exercise actual installed
        # prose/value sender with synthetic UI, not a replacement bridge.
        self.f.plan["tasks"] = self.f.plan["tasks"][:2]
        self.f.plan["required_task_keys"] = self.f.plan["required_task_keys"][:2]
        self.f.evidence["editable_targets"] = self.f.evidence["editable_targets"][:2]
        self.f.save_evidence()
        self.call("init")
        request_path = self.f.root / "bridge-request.json"
        self.f.write_json(request_path, self.f.request())
        config = {"state": str(self.f.state_path), "continuation": str(request_path),
            "python": sys.executable, "expectBlocked": False, "steps": [{"key": key,
                "kind": "prose" if key == "report_prose" else "sheet",
                "before": self.f.preflight(key), "after": self.f.postcheck(key)}
                for key in self.f.plan["required_task_keys"]]}
        config_path = self.f.root / "bridge-input.json"
        self.f.write_json(config_path, config)
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node is required for real sender bridge validation")
        result = subprocess.run([node, str(Path(__file__).with_name("test_update_bridge.mjs")), str(config_path)],
            capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)["sends"], 2)
        self.assertEqual(self.call("next")["status"], "READY_FOR_FINAL_QA")

    def test_planner_mode_ready_without_copy_or_rebuild(self):
        request = self.f.request()
        request.update(scope_resolved=True, template_id="weekly-2026-10-v2", changed_artifacts=["report"],
            has_verified_period=False, template_preflight={"template_id":"weekly-2026-10-v2",
                "source_layout_matches":True, "observation_ref":"fixture://actual-template", "location_archive_ref":"fixture://actual-location"})
        result = plan(request, json.loads(POLICY.read_text()))
        self.assertEqual(result["status"], "READY", result)
        self.assertFalse(result["copy_week"])
        self.assertFalse(result["rebuild_comparison"])
        self.assertFalse(result["rebind_supported"])
        request["has_verified_period"] = True
        self.assertEqual(plan(request, json.loads(POLICY.read_text()))["status"], "BLOCKED")


class BottomAddRowsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.f = DraftFixture(Path(self.temp.name))
        task = self.f.task("cleanup")
        task["intent"].update(operation="append_rows", structure_transport="bottom_add_rows",
            expected_native_block_id="block-cleanup", native_rows_before=4, native_rows_after=6,
            rows_to_add=2, target_rows=[5, 6], target_range="A5:C6",
            expected_existing_values=[["ID", "商家", "数量"], ["1", "甲", "2"], ["2", "乙", "3"], ["3", "丙", "4"]])
        task["verified_target"]["range"] = "A5:C6"
        self.f.plan["tasks"] = [task]
        self.f.plan["required_task_keys"] = ["cleanup"]
        self.f.evidence["editable_targets"] = [self.f.evidence["editable_targets"][-1]]
        self.f.evidence["editable_targets"][0]["range"] = "A5:C6"
        self.f.save_evidence()

    def tearDown(self):
        self.temp.cleanup()

    def call(self, command, expect=0, **kw):
        code, result = self.f.call(command, **kw)
        self.assertEqual(code, expect, result)
        return result

    def pre(self):
        result = self.f.common_observation("cleanup")
        result.update(observed_native_block_id="block-cleanup", observed_native_row_count=4,
            observed_existing_values=copy.deepcopy(self.f.task("cleanup")["intent"]["expected_existing_values"]),
            observed_add_control_block_id="block-cleanup", observed_add_rows_count=2,
            add_rows_control_result_ref="fixture://actual-visible-bottom-add-2")
        return result

    def post(self):
        result = self.f.common_observation("cleanup")
        result.update(observed_native_block_id="block-cleanup", observed_native_row_count=6,
            observed_existing_values=copy.deepcopy(self.f.task("cleanup")["intent"]["expected_existing_values"]),
            observed_appended_values=[["", "", ""], ["", "", ""]],
            observed_anchors=copy.deepcopy(self.f.task("cleanup")["intent"]["expected_anchors"]),
            observed_result_ref="fixture://actual-table-after-append")
        return result

    def test_native_bottom_add_two_once_without_fabricated_menu(self):
        self.call("init")
        self.call("begin", observation=self.pre())
        self.call("begin", observation=self.pre(), expect=2)
        self.call("record", observation=self.post())
        self.assertEqual(self.call("next")["status"], "READY_FOR_FINAL_QA")
        state = json.loads(self.f.state_path.read_text())
        self.assertEqual(state["tasks"][0]["attempts"], 1)
        self.assertNotIn("menu_row_interval", state["tasks"][0]["preflight_observation"])

    def test_wrong_block_count_control_or_header_preflight_never_authorizes(self):
        self.call("init")
        for key, value in [("observed_native_block_id", "other-block"), ("observed_native_row_count", 5),
                ("observed_add_control_block_id", "history-block"), ("observed_add_rows_count", 6),
                ("observed_add_rows_count", True), ("add_rows_control_result_ref", "clipboard:input")]:
            with self.subTest(key=key):
                self.call("begin", expect=2, observation=dict(self.pre(), **{key: value}))
        pre = self.pre()
        pre["observed_existing_values"][0][0] = "changed-header"
        self.call("begin", expect=2, observation=pre)
        self.assertEqual(json.loads(self.f.state_path.read_text())["tasks"][0]["attempts"], 0)

    def test_postcheck_requires_actual_rows_blank_cells_and_preservation(self):
        from check_write_intent import check
        self.call("init")
        self.call("begin", observation=self.pre())
        for key, value in [("observed_native_block_id", "other-block"), ("observed_native_row_count", 5),
                ("observed_appended_values", [["", "", ""]]),
                ("observed_appended_values", [["old", "", ""], ["", "", ""]]),
                ("observed_existing_values", [["changed", "header", ""]])]:
            with self.subTest(key=key):
                intent = dict(self.f.task("cleanup")["intent"], **dict(self.post(), **{key: value}), phase="postcheck")
                self.assertTrue(check(intent))
        post = self.post()
        post["observed_native_row_count"] = 5
        self.call("record", observation=post, expect=2)
        self.assertNotEqual(self.call("next")["status"], "READY_FOR_FINAL_QA")

    def test_invalid_append_plan_or_header_target_is_rejected(self):
        original = copy.deepcopy(self.f.plan)
        for change in [{"rows_to_add": 6}, {"native_rows_after": 5}, {"target_rows": [1, 2]},
                {"expected_native_block_id": "other-block"}, {"structure_transport": "row_menu"},
                {"operation": "insert_rows"}]:
            with self.subTest(change=change):
                self.f.plan = copy.deepcopy(original)
                self.f.task("cleanup")["intent"].update(change)
                self.f.write_plan()
                self.call("init", expect=2)

    def test_expansion_7_to_74_preserves_all_seven_existing_rows(self):
        intent = self.f.task("cleanup")["intent"]
        old = [["a", "b", "c"] for _ in range(7)]
        intent.update(native_rows_before=7, native_rows_after=74, rows_to_add=67,
                      target_rows=[8, 74], target_range="A8:C74", expected_existing_values=old)
        self.f.task("cleanup")["verified_target"]["range"] = "A8:C74"
        self.f.evidence["editable_targets"][0]["range"] = "A8:C74"
        self.f.save_evidence()
        self.call("init")
        pre = self.pre()
        pre.update(observed_native_row_count=7, observed_add_rows_count=67)
        self.call("begin", observation=pre)
        post = self.post()
        post.update(observed_native_row_count=74, observed_appended_values=[["", "", ""] for _ in range(67)])
        self.call("record", observation=post)
        self.assertEqual(self.call("next")["status"], "READY_FOR_FINAL_QA")

    def test_legacy_update_mode_cannot_gain_bottom_add_rows(self):
        self.f.plan["mode"] = "amendment"
        self.f.plan.pop("draft_preflight")
        self.f.plan["prior_acceptance_ref"] = "fixture://accepted"
        self.f.write_plan()
        self.call("init", expect=2)


if __name__ == "__main__":
    unittest.main()
