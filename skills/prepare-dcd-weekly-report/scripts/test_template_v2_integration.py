"""Template selection/dispatch tests; no browser or workbook mutations."""
import json
import unittest
from pathlib import Path
from plan_weekly_run import plan, POLICY, TEMPLATE_V2
from validate_profile import validate


class TemplateIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads(POLICY.read_text())
        self.request = {
            "mode": "full_week", "template_id": TEMPLATE_V2,
            "has_verified_period": False, "scope_resolved": True,
            "changed_artifacts": ["report"],
            "continuation": {
                "identity": {"owner": "示例", "report_url": "https://tenant.test/report", "period": "2026-10-W3"},
                "workflow_authorized": True, "authorization_ref": "fixture-user-request", "issues": []
            }
        }

    def test_missing_v2_live_position_preflight_blocks(self):
        result = plan(self.request, self.policy)
        self.assertFalse(result["allowed_ui_write"])
        self.assertTrue(any("semantic-location" in item for item in result["blockers"]))

    def test_declared_template_screenshot_alone_is_not_a_live_match(self):
        self.request["template_preflight"] = {"template_id": TEMPLATE_V2, "source_layout_matches": False,
                                              "observation_ref": "screenshot", "location_archive_ref": "archive"}
        self.assertFalse(plan(self.request, self.policy)["allowed_ui_write"])

    def test_matching_live_preflight_retains_original_gates(self):
        self.request["template_preflight"] = {"template_id": TEMPLATE_V2, "source_layout_matches": True,
                                              "observation_ref": "live-observation", "location_archive_ref": "live-archive"}
        self.assertTrue(plan(self.request, self.policy)["allowed_ui_write"])
        self.request["continuation"]["workflow_authorized"] = False
        self.assertFalse(plan(self.request, self.policy)["allowed_ui_write"])

    def test_audit_does_not_require_live_binding_or_allow_mutation(self):
        self.request["mode"] = "audit_skill"
        result = plan(self.request, self.policy)
        self.assertEqual(result["status"], "READY")
        self.assertFalse(result["allowed_ui_write"])
        self.assertIn("independent_paid_section", result["template_policy"]["protected"])

    def test_unknown_template_rejected(self):
        self.request["template_id"] = "guessed-version"
        with self.assertRaises(ValueError):
            plan(self.request, self.policy)

    def test_machine_layout_matches_user_rows_and_deferred_regions(self):
        layout = json.loads((Path(__file__).resolve().parents[1] / "config/weekly-template-v2.json").read_text())
        self.assertEqual(len(layout["vehicle_progress"]["headers"]), 7)
        self.assertEqual(layout["vehicle_progress"]["fields"][4], "vehicle_previous_total")
        self.assertEqual(layout["vehicle_progress"]["protected_columns"], [1])
        self.assertEqual(layout["vehicle_details"]["inventory_decline"]["source_sheet"], "库存下滑≥3")
        self.assertEqual(layout["vehicle_details"]["annual_unrecovered"]["baseline"], "prior_year_12_31")
        self.assertEqual(layout["vehicle_plan"]["section_path"], ["一、车源进度", "下周目标规划"])
        self.assertEqual(layout["commercial_consumption"]["daily_growth_basis"], "monthly_daily_average")
        self.assertEqual(layout["commercial_consumption"]["value_rows"], [2, 4, 6])
        self.assertEqual(layout["deferred_sections"][0]["section_path"], ["三、独立付费专项"])

    def test_profile_rejects_mixed_daily_basis_and_unknown_version(self):
        for template in ({"id": "unknown"}, {"id": TEMPLATE_V2, "commercial_daily_growth_basis": "mixed"},
                         {"id": TEMPLATE_V2, "independent_paid_policy": "write"}):
            self.assertTrue(any("template" in error for error in validate({"template": template})))


if __name__ == "__main__":
    unittest.main()
