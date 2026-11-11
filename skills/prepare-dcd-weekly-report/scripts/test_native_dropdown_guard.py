"""Synthetic one-cell metadata checks; no live data or browser operations."""
import contextlib
import copy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from native_dropdown_guard import check_dropdown_change, evaluate, main


def fixture():
    target = {"document_url": "https://example.invalid/workbook", "sheet": "current", "cell": "G40",
              "id_cell": "A40", "owner_cell": "D40", "protected_cell": "H40", "old_value": "", "protected_value": "是"}
    source = {"document_url": target["document_url"], "sheet": "history", "cell": "H58", "id_cell": "A58", "owner_cell": "D58",
              "owner": "fixture-owner", "merchant_id": "90321", "value": "短期掉签", "evidence_ref": "fixture://historical-source-H58"}
    plan = {"schema": "native-dropdown-append.v1", "operation_id": "one-cell-90321-G40", "authorization_ref": "user://bounded-exact-label",
            "owner": "fixture-owner", "merchant_id": "90321", "target": target, "source": source,
            "old_options": [f"original-{i}" for i in range(10)], "append_option": "短期掉签"}
    identity = {"document_url": target["document_url"], "sheet": target["sheet"], "selected_range": "G40", "id_cell": "A40", "owner_cell": "D40",
                "owner": plan["owner"], "merchant_id": plan["merchant_id"], "target_value": "", "protected_cell": "H40", "protected_value": "是"}
    observation = {"operation_id": plan["operation_id"],
        "before": {**identity, "old_options": list(plan["old_options"]), "dialog_options": plan["old_options"] + ["短期掉签"],
                   "apply_to_all_same_settings": False, "evidence_ref": "fixture://staged-dialog"},
        "after": {**identity, "target_options": plan["old_options"] + ["短期掉签"], "evidence_ref": "fixture://target-rule-and-H-readback"}}
    return plan, observation


class NativeDropdownTests(unittest.TestCase):
    def test_exact_append_pre_and_post_preserve_inputs_and_do_not_claim_value_write(self):
        plan, observation = fixture()
        original = copy.deepcopy([plan, observation])
        self.assertEqual(check_dropdown_change(plan, observation, "precheck"), [])
        result = evaluate(plan, observation, "postcheck")
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "SETTINGS_VERIFIED_VALUE_NOT_WRITTEN")
        self.assertEqual(result["writes_performed"], 0)
        self.assertEqual([plan, observation], original)

    def test_apply_to_all_is_explicit_false_not_missing_zero_or_string(self):
        for value in (True, None, 0, "false", "False"):
            plan, observed = fixture()
            observed["before"]["apply_to_all_same_settings"] = value
            with self.subTest(value=value):
                self.assertTrue(check_dropdown_change(plan, observed, "precheck"))
                self.assertTrue(check_dropdown_change(plan, observed, "postcheck"))

    def test_forbid_other_column_range_and_wrong_source_row(self):
        for cell in ("H40", "G40:G41", "G40:G40", "G:G", "$G$40", "G0"):
            plan, observed = fixture()
            plan["target"]["cell"] = cell
            observed["before"]["selected_range"] = cell
            with self.subTest(cell=cell):
                self.assertTrue(check_dropdown_change(plan, observed, "precheck"))
        plan, observed = fixture()
        plan["source"]["id_cell"] = "A59"
        self.assertTrue(check_dropdown_change(plan, observed, "precheck"))

    def test_old_options_are_exact_ordered_ten_and_only_exact_label_is_appended(self):
        for change in ("remove", "edit", "reorder", "extra", "duplicate", "substitute", "not_at_end"):
            plan, observed = fixture()
            options = observed["before"]["dialog_options"]
            if change == "remove": options.pop(0)
            if change == "edit": options[0] = "renamed"
            if change == "reorder": options[0], options[1] = options[1], options[0]
            if change == "extra": options.append("unrequested")
            if change == "duplicate": options.append("短期掉签")
            if change == "substitute": options[-1] = "短期掉签-余额不足未及时续费"
            if change == "not_at_end": options.insert(0, options.pop())
            with self.subTest(change=change):
                self.assertTrue(check_dropdown_change(plan, observed, "precheck"))
                observed["after"]["target_options"] = options
                self.assertTrue(check_dropdown_change(plan, observed, "postcheck"))

    def test_target_owner_id_sheet_selection_empty_G_and_H_before_are_bound(self):
        for phase in ("before", "after"):
            for key, value in (("owner", "other"), ("merchant_id", "93346"), ("sheet", "other"), ("selected_range", "G41"),
                               ("target_value", "短期掉签"), ("protected_value", "否"), ("protected_cell", "H41"), ("id_cell", "A41")):
                plan, observed = fixture()
                observed[phase][key] = value
                with self.subTest(phase=phase, key=key):
                    self.assertTrue(check_dropdown_change(plan, observed, "postcheck"))

    def test_source_identity_exact_label_and_observation_evidence_are_required(self):
        for change in ("source_owner", "source_id", "placeholder_id", "source_label", "source_ref", "before_ref", "after_ref", "reused_precheck", "operation", "missing_before", "missing_after"):
            plan, observed = fixture()
            if change == "source_owner": plan["source"]["owner"] = "other"
            if change == "source_id": plan["source"]["merchant_id"] = "other"
            if change == "placeholder_id": plan["merchant_id"] = plan["source"]["merchant_id"] = "unknown"
            if change == "source_label": plan["append_option"] = plan["source"]["value"] = "余额不足"
            if change == "source_ref": plan["source"]["evidence_ref"] = ""
            if change == "before_ref": observed["before"]["evidence_ref"] = "clipboard://input"
            if change == "after_ref": observed["after"]["evidence_ref"] = None
            if change == "reused_precheck": observed["after"]["evidence_ref"] = observed["before"]["evidence_ref"]
            if change == "operation": observed["operation_id"] = "another-operation"
            if change == "missing_before": del observed["before"]
            if change == "missing_after": del observed["after"]
            with self.subTest(change=change):
                self.assertTrue(check_dropdown_change(plan, observed, "postcheck"))

    def test_post_requires_actual_options_and_does_not_trust_precheck_alone(self):
        plan, observed = fixture()
        observed["after"]["target_options"] = list(plan["old_options"])
        self.assertTrue(check_dropdown_change(plan, observed, "postcheck"))
        plan, observed = fixture()
        observed["after"]["apply_to_all_same_settings"] = True
        self.assertTrue(check_dropdown_change(plan, observed, "postcheck"))

    def test_cli_sha_bound_and_nonmutating(self):
        plan, observed = fixture()
        with tempfile.TemporaryDirectory() as directory:
            plan_path, obs_path = Path(directory) / "plan.json", Path(directory) / "observed.json"
            plan_path.write_text(json.dumps(plan))
            obs_path.write_text(json.dumps(observed))
            original = plan_path.read_bytes()
            digest = hashlib.sha256(original).hexdigest()
            args = ["--plan", str(plan_path), "--expected-plan-sha256", digest, "--observation", str(obs_path), "--phase", "postcheck"]
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                self.assertEqual(main(args), 0)
            self.assertEqual(json.loads(output.getvalue())["frozen_plan_sha256"], digest)
            plan_path.write_text(json.dumps({**plan, "owner": "changed"}))
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(main(args), 2)


class InheritedDropdownV2Tests(unittest.TestCase):
    def fixture(self):
        options = [{"value": f"old-{i}", "color": "#123456"} for i in range(9)]
        extra = {"value": "短期掉签-回捞有风险", "color": "#eef6c6"}
        settings = {"supportMultipleValues": False, "ignoreCase": False, "highlight": True}
        target = {"document_url": "https://example.invalid/report", "sheet": "annual",
            "table_identity": "actual-native-table", "cell": "H27", "field_name": "掉签归因",
            "id_cell": "A27", "owner_cell": "D27", "owner": "fixture-owner", "merchant_id": "174350",
            "value": "old-0", "protected_cell": "I27", "protected_value": "",
            "options": options, "settings": settings, "evidence_ref": "fixture://before-native"}
        source = {**copy.deepcopy(target), "cell": "H24", "id_cell": "A24", "owner_cell": "D24",
            "value": extra["value"], "options": options + [extra], "evidence_ref": "fixture://historical-native"}
        neighbor = {k: target[k] for k in ("document_url", "sheet", "table_identity")}
        neighbor.update(cell="H28", value="old-1", options=options, settings=settings, evidence_ref="fixture://neighbor-before")
        plan = {"schema": "native-dropdown-inherit.v2", "operation_id": "inherit-one",
            "authorization_ref": "user://same-id-native-inheritance", "owner": target["owner"],
            "merchant_id": target["merchant_id"], "target": target, "source": source,
            "append_option": extra, "neighbor": neighbor}
        observation = {"operation_id": plan["operation_id"],
            "before": {**copy.deepcopy(target), "dialog_options": options + [extra],
                       "apply_to_all_same_settings": False, "evidence_ref": "fixture://dialog"},
            "after": {**copy.deepcopy(target), "options": options + [extra], "evidence_ref": "fixture://after-native"},
            "neighbor_after": {**copy.deepcopy(neighbor), "evidence_ref": "fixture://neighbor-after"}}
        return plan, observation

    def test_exact_inheritance_preserves_nonempty_value_and_original_options(self):
        plan, obs = self.fixture(); original = copy.deepcopy((plan, obs))
        for phase in ("precheck", "postcheck"):
            self.assertEqual(check_dropdown_change(plan, obs, phase), [])
            self.assertTrue(evaluate(plan, obs, phase)["ok"])
        self.assertEqual((plan, obs), original)

    def test_reject_identity_options_colors_propagation_and_changed_values(self):
        def bad_source_id(p, o): p["source"]["merchant_id"] = "999"
        def bad_color(p, o): p["source"]["options"][0] = {"value": "old-0", "color": "#ffffff"}
        def bad_order(p, o): p["source"]["options"] = list(reversed(p["source"]["options"]))
        def bad_column(p, o): p["target"]["cell"] = "I27"
        def bad_protected(p, o): o["after"]["protected_value"] = "是"
        def bad_value(p, o): o["after"]["value"] = p["append_option"]["value"]
        def bad_propagation(p, o): o["before"]["apply_to_all_same_settings"] = True
        def bad_neighbor(p, o): o["neighbor_after"]["options"] = p["source"]["options"]
        def bad_freshness(p, o): o["after"]["evidence_ref"] = o["before"]["evidence_ref"]
        def bad_settings(p, o): p["source"]["settings"]["highlight"] = False
        def bad_neighbor_table(p, o): p["neighbor"]["table_identity"] = "unrelated-table"
        def bad_neighbor_column(p, o): p["neighbor"]["cell"] = "Z28"
        def bad_after_propagation(p, o): o["after"]["apply_to_all_same_settings"] = True
        def bad_neighbor_value(p, o): o["neighbor_after"]["value"] = "old-2"
        for mutation in (bad_source_id, bad_color, bad_order, bad_column, bad_protected,
                         bad_value, bad_propagation, bad_neighbor, bad_freshness, bad_settings,
                         bad_neighbor_table, bad_neighbor_column, bad_after_propagation, bad_neighbor_value):
            with self.subTest(mutation=mutation.__name__):
                plan, obs = self.fixture()
                plan, obs = copy.deepcopy(plan), copy.deepcopy(obs)
                mutation(plan, obs)
                self.assertTrue(check_dropdown_change(plan, obs, "postcheck"))


if __name__ == "__main__":
    unittest.main()
