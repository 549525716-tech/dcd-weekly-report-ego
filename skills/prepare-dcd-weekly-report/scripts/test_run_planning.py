import json
import unittest
from unittest.mock import Mock
from plan_weekly_run import POLICY, plan


class LegacyFixedRoutingTests(unittest.TestCase):
    """Synthetic legacy policy compatibility, not the active role requirement."""

    def setUp(self):
        self.policy = json.loads(POLICY.read_text())
        self.policy["model_policy"] = "explicit_role_profile"
        for cfg in self.policy["roles"].values():
            cfg.update(model="gpt-6-astra", reasoning_effort="xhigh")
        self.policy["dispatch"]["retained_controller_profiles"] = {"gpt-6-astra": ["xhigh"]}
        self.req = {"mode": "amendment", "has_verified_period": True,
                    "scope_resolved": True, "changed_artifacts": ["report", "vehicle_plan"],
                    "available_models": ["gpt-6-astra", "gpt-5.6-sol"],
                    "continuation": {"identity": {"owner": "测试甲", "report_url": "https://tenant.test/wiki/report", "period": "2026-09-W3"},
                                     "workflow_authorized": True, "authorization_ref": "user:full-workflow", "issues": []},
                    "ui_holder": {"agent": "root", "authorized": True, "binding_verified": True,
                                  "model": "gpt-6-astra", "reasoning_effort": "xhigh"}}

    def run_plan(self, **kwargs):
        return plan(dict(self.req, **kwargs), self.policy)

    def test_small_amendment_has_one_qa_no_copy_or_handoff(self):
        p = self.run_plan()
        self.assertEqual(p["controller"], "root")
        self.assertFalse(p["copy_week"])
        self.assertFalse(p["rebuild_comparison"])
        self.assertEqual([r["role"] for r in p["dispatch"]], ["independent_qa"])
        self.assertEqual(p["qa_scope"], ["report", "vehicle_plan"])

    def test_existing_workbook_no_agent_no_ui(self):
        p = self.run_plan(mode="deliver_existing", available_models=[])
        self.assertEqual(p["dispatch"], [])
        self.assertFalse(p["allowed_ui_write"])
        self.assertEqual(p["status"], "READY")

    def test_new_period_existing_sheet_does_not_require_fake_prior_acceptance(self):
        target = {"url":"https://tenant.test/wiki/report", "owner":"测试甲", "period":"2026-09-W3",
                  "sheet":"主城车源", "range":"E14:J14", "preflight_ref":"observed-preflight.json"}
        p = self.run_plan(mode="sheet_update", changed_artifacts=["vehicle_plan"], verified_target=target)
        self.assertEqual(p["status"], "READY")
        self.assertFalse(p["copy_week"])
        self.assertTrue(p["rebuild_comparison"])
        self.assertTrue(p["allowed_ui_write"])
        self.assertNotIn("latest_acceptance", p["required_material"])
        self.assertEqual([r["role"] for r in p["dispatch"]], ["independent_qa"])

    def test_sheet_update_missing_or_mismatched_target_blocks(self):
        for target in [None, {}, {"url":"https://wrong.test/wiki/report", "owner":"测试甲", "period":"2026-09-W3",
                                "sheet":"主城车源", "range":"E14:J14", "preflight_ref":"observed.json"}]:
            p = self.run_plan(mode="sheet_update", changed_artifacts=["vehicle_plan"], verified_target=target)
            self.assertEqual(p["status"], "BLOCKED")
            self.assertFalse(p["allowed_ui_write"])

    def test_sheet_update_cannot_expand_to_report(self):
        p = self.run_plan(mode="sheet_update", changed_artifacts=["report"])
        self.assertFalse(p["allowed_ui_write"])

    def test_new_week_no_holder_one_executor_and_qa(self):
        p = self.run_plan(mode="full_week", has_verified_period=False, ui_holder=None)
        self.assertEqual([r["role"] for r in p["dispatch"]], ["executor", "independent_qa"])
        self.assertTrue(all(r["fork_turns"] == "none" for r in p["dispatch"]))
        self.assertEqual(p["dispatch"][-1]["reasoning_effort"], "xhigh")
        self.assertEqual((p["dispatch"][0]["model"], p["dispatch"][0]["reasoning_effort"]),
                         ("gpt-6-astra", "xhigh"))

    def test_existing_period_cannot_be_recopied(self):
        p = self.run_plan(mode="full_week")
        self.assertEqual(p["status"], "BLOCKED")
        self.assertFalse(p["allowed_ui_write"])

    def test_unresolved_scope_requires_decision_not_silent_execution(self):
        p = self.run_plan(scope_resolved=False, current_model=None)
        self.assertEqual(p["status"], "BLOCKED")
        self.assertEqual(p["dispatch"][0]["role"], "decision")

    def test_actual_astra_controller_can_decide_but_needs_independent_qa(self):
        p = self.run_plan(scope_resolved=False, current_model="gpt-6-astra", current_reasoning_effort="xhigh")
        self.assertEqual(p["decision_actor"], "current_controller_before_execution")
        self.assertEqual([r["role"] for r in p["dispatch"]], ["independent_qa"])
        self.assertFalse(p["allowed_ui_write"])

    def test_missing_qa_does_not_fall_back(self):
        p = self.run_plan(available_models=["gpt-5.6-luna"])
        self.assertEqual(p["status"], "BLOCKED")
        self.assertFalse(p["allowed_ui_write"])

    def test_unverified_holder_is_not_trusted(self):
        p = self.run_plan(ui_holder={"agent": "root", "authorized": True, "binding_verified": False})
        self.assertEqual(p["status"], "BLOCKED")
        self.assertNotIn("executor", [r["role"] for r in p["dispatch"]])

    def test_audit_has_no_ui_or_spreadsheet_authoring(self):
        p = self.run_plan(mode="audit_skill", independent_local_work=True)
        self.assertFalse(p["allowed_ui_write"])
        self.assertEqual([r["role"] for r in p["dispatch"]], ["data_engineer", "independent_qa"])

    def test_malformed_or_empty_write_scope_rejected(self):
        with self.assertRaises(ValueError):
            self.run_plan(changed_artifacts=["report", "report"])
        with self.assertRaises(ValueError):
            self.run_plan(scope_resolved="true")
        self.assertEqual(self.run_plan(changed_artifacts=[])["status"], "BLOCKED")

    def test_luna_holder_stops_new_writes_without_competing_controller(self):
        p = self.run_plan(ui_holder=dict(self.req["ui_holder"], model="gpt-5.6-luna", reasoning_effort="medium"))
        self.assertEqual(p["status"], "BLOCKED")
        self.assertFalse(p["allowed_ui_write"])
        self.assertNotIn("executor", [r["role"] for r in p["dispatch"]])

    def test_unknown_model_or_low_effort_does_not_claim_upgrade(self):
        for model, effort in [(None, None), ("gpt-5.6-sol", "low"), ("gpt-6-astra", "high")]:
            p = self.run_plan(ui_holder=dict(self.req["ui_holder"], model=model, reasoning_effort=effort))
            self.assertEqual(p["status"], "BLOCKED")

    def test_old_sol_holder_requires_safe_astra_transfer(self):
        p = self.run_plan(ui_holder=dict(self.req["ui_holder"], model="gpt-5.6-sol", reasoning_effort="high"))
        self.assertEqual(p["status"], "BLOCKED")
        self.assertFalse(p["allowed_ui_write"])
        self.assertEqual([r["role"] for r in p["dispatch"]], ["independent_qa"])

    def test_astra_unavailable_no_sol_or_luna_fallback(self):
        p = self.run_plan(ui_holder=None, available_models=["gpt-5.6-sol", "gpt-5.6-luna"])
        self.assertFalse(p["allowed_ui_write"])
        self.assertEqual(p["dispatch"][0]["model"], "gpt-6-astra")

    def test_optional_data_work_is_high_capability_not_mandatory(self):
        p = self.run_plan(mode="audit_skill", independent_local_work=True)
        self.assertEqual((p["dispatch"][0]["model"], p["dispatch"][0]["reasoning_effort"]), ("gpt-6-astra", "xhigh"))
        self.assertNotIn("data_engineer", [r["role"] for r in self.run_plan()["dispatch"]])

    def test_all_dispatched_roles_use_requested_astra_profile(self):
        p = self.run_plan(mode="full_week", has_verified_period=False, ui_holder=None,
                          scope_resolved=False, independent_local_work=True)
        self.assertEqual({r["role"] for r in p["dispatch"]},
                         {"decision", "executor", "data_engineer", "independent_qa"})
        self.assertEqual({(r["model"], r["reasoning_effort"]) for r in p["dispatch"]},
                         {("gpt-6-astra", "xhigh")})
        self.assertTrue(all(r["spawn_args"] == {"model": "gpt-6-astra", "reasoning_effort": "xhigh", "fork_turns": "none"}
                            for r in p["dispatch"]))

    def test_lost_luna_handle_is_not_permission_to_compete(self):
        p = self.run_plan(ui_holder=dict(self.req["ui_holder"], model="gpt-5.6-luna", binding_verified=False))
        self.assertFalse(p["allowed_ui_write"])
        self.assertNotIn("executor", [r["role"] for r in p["dispatch"]])

    def test_current_astra_unknown_or_lower_effort_gets_qualified_decision(self):
        for effort in [None, "medium", "high"]:
            p = self.run_plan(scope_resolved=False, current_model="gpt-6-astra", current_reasoning_effort=effort)
            self.assertNotIn("decision_actor", p)
            self.assertEqual(p["dispatch"][0]["role"], "decision")

    def test_live_modes_receive_contingency_even_when_blocked(self):
        for changes in ({}, {"mode": "full_week", "has_verified_period": False, "ui_holder": None},
                        {"ui_holder": dict(self.req["ui_holder"], binding_verified=False)}):
            p = self.run_plan(**changes)
            self.assertIn(p["contingency"]["reference"], p["required_material"])
            self.assertEqual(p["contingency"]["no_progress_diagnosis_seconds"], 120)
            self.assertEqual(p["contingency"]["same_incident_no_evidence_stop_seconds"], 300)
        self.assertFalse(self.run_plan(ui_holder=dict(self.req["ui_holder"], binding_verified=False))["allowed_ui_write"])

    def test_nonlive_modes_do_not_activate_live_emergency_process(self):
        for mode in ["deliver_existing", "audit_skill"]:
            p = self.run_plan(mode=mode)
            self.assertNotIn("contingency", p)
            self.assertFalse(p["allowed_ui_write"])


class RunPlanningTests(unittest.TestCase):
    def setUp(self):
        self.policy = json.loads(POLICY.read_text())
        self.req = {"mode": "amendment", "has_verified_period": True, "scope_resolved": True,
                    "changed_artifacts": ["report", "vehicle_plan"],
                    "continuation": {"identity": {"owner": "测试甲", "report_url": "https://tenant.test/wiki/report", "period": "2026-09-W3"},
                                     "workflow_authorized": True, "authorization_ref": "user:full-workflow", "issues": []},
                    "ui_holder": {"agent": "root", "authorized": True, "binding_verified": True}}

    def run_plan(self, **kwargs):
        return plan(dict(self.req, **kwargs), self.policy)

    def test_real_spawn_parameter_shape_omits_model_and_effort_for_every_role(self):
        p = self.run_plan(mode="full_week", has_verified_period=False, ui_holder=None,
                          scope_resolved=False, independent_local_work=True,
                          decision_requires_separate_actor=True)
        self.assertEqual({r["role"] for r in p["dispatch"]},
                         {"decision", "executor", "data_engineer", "independent_qa"})
        fake_spawn = Mock()
        for item in p["dispatch"]:
            self.assertEqual((item["model"], item["reasoning_effort"]), ("inherit", "inherit"))
            fake_spawn(task_name=item["role"], message="bounded synthetic task", **item["spawn_args"])
        for call in fake_spawn.call_args_list:
            self.assertEqual(set(call.kwargs), {"task_name", "message", "fork_turns"})
            self.assertEqual(call.kwargs["fork_turns"], "none")

    def test_inheritance_does_not_require_available_model_whitelist(self):
        for available in ([], ["gpt-5.6-luna"]):
            p = self.run_plan(mode="full_week", has_verified_period=False, ui_holder=None,
                              available_models=available)
            self.assertEqual(p["status"], "READY")
            self.assertTrue(p["allowed_ui_write"])
            self.assertEqual([r["role"] for r in p["dispatch"]], ["executor", "independent_qa"])

    def test_unknown_session_metadata_is_null_not_an_invented_id(self):
        item = self.run_plan()["dispatch"][0]
        self.assertIsNone(item["session_metadata"]["model"])
        self.assertIsNone(item["session_metadata"]["reasoning_effort"])
        self.assertEqual(item["model_policy"], "inherit_current_session")

    def test_observed_metadata_is_recorded_without_explicit_spawn_override(self):
        item = self.run_plan(current_model="runtime-observed-model", current_reasoning_effort="medium")["dispatch"][0]
        self.assertEqual(item["session_metadata"]["model"], "runtime-observed-model")
        self.assertEqual(item["session_metadata"]["reasoning_effort"], "medium")
        self.assertEqual(item["spawn_args"], {"fork_turns": "none"})

    def test_safe_existing_holder_is_retained_even_when_metadata_unknown_or_old(self):
        for metadata in ({}, {"model": None, "reasoning_effort": None},
                         {"model": "gpt-5.6-luna", "reasoning_effort": "low"}):
            p = self.run_plan(ui_holder=dict(self.req["ui_holder"], **metadata))
            self.assertEqual(p["status"], "READY")
            self.assertEqual(p["controller"], "root")
            self.assertEqual([r["role"] for r in p["dispatch"]], ["independent_qa"])
            self.assertTrue(p["handoff"].startswith("none"))

    def test_holder_inheritance_marker_is_unknown_metadata_not_a_model_id(self):
        for value in ("inherit", " inherit ", "unknown", "", None, {}, True):
            p = self.run_plan(ui_holder=dict(self.req["ui_holder"], model=value, reasoning_effort=value))
            self.assertEqual(p["status"], "READY")
            self.assertTrue(p["allowed_ui_write"])
            self.assertEqual(p["controller"], "root")
            self.assertIsNone(p["controller_model"])
            self.assertIsNone(p["controller_effort"])
            self.assertEqual([r["role"] for r in p["dispatch"]], ["independent_qa"])
            self.assertTrue(p["handoff"].startswith("none"))

    def test_known_holder_metadata_is_preserved_without_forcing_model_handoff(self):
        p = self.run_plan(ui_holder=dict(self.req["ui_holder"], model="runtime-observed-model", reasoning_effort="medium"))
        self.assertEqual(p["controller_model"], "runtime-observed-model")
        self.assertEqual(p["controller_effort"], "medium")
        self.assertTrue(p["allowed_ui_write"])
        self.assertNotIn("executor", [r["role"] for r in p["dispatch"]])

    def test_current_inherited_session_can_decide_without_claiming_model_id(self):
        p = self.run_plan(scope_resolved=False)
        self.assertEqual(p["decision_actor"], "current_controller_before_execution")
        self.assertEqual([r["role"] for r in p["dispatch"]], ["independent_qa"])
        self.assertFalse(p["allowed_ui_write"])

    def test_unsafe_existing_binding_stops_writes_without_competing_executor(self):
        for patch in ({"authorized": False}, {"binding_verified": False}):
            p = self.run_plan(ui_holder=dict(self.req["ui_holder"], **patch))
            self.assertFalse(p["allowed_ui_write"])
            self.assertNotIn("executor", [r["role"] for r in p["dispatch"]])

    def test_existing_file_handoff_still_needs_no_actor_or_ui(self):
        p = self.run_plan(mode="deliver_existing")
        self.assertEqual(p["status"], "READY")
        self.assertEqual(p["dispatch"], [])
        self.assertFalse(p["allowed_ui_write"])

    def test_inheritance_marker_is_not_valid_observed_model_metadata(self):
        for key in ("current_model", "current_reasoning_effort"):
            with self.assertRaises(ValueError):
                self.run_plan(**{key: "inherit"})

    def test_mixed_inherited_and_fixed_profile_is_rejected(self):
        self.policy["roles"]["independent_qa"]["reasoning_effort"] = "high"
        with self.assertRaises(ValueError):
            self.run_plan()


if __name__ == "__main__":
    unittest.main()
