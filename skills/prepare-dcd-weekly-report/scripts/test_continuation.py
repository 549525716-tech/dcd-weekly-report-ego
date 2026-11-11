import json
import unittest

from resolve_continuation import resolve_continuation, scoped_profile_rules
from plan_weekly_run import POLICY, plan


class ContinuationTests(unittest.TestCase):
    def setUp(self):
        self.identity = {"owner": "测试甲", "report_url": "https://tenant.test/wiki/report", "period": "2026-09-W3"}
        self.packet = {"identity": self.identity, "workflow_authorized": True,
                       "authorization_ref": "user-request:full-workflow", "issues": []}

    def run_case(self, *issues):
        return resolve_continuation(dict(self.packet, issues=list(issues)))

    def resolution(self, kind="planned_amount", source="standing_user_rule", basis="plan"):
        return {"id": "promotion", "kind": kind, "resolution": {
            "source": source, "scope": dict(self.identity), "evidence_ref": "rule:local-scoped",
            "value": 2800, "basis": basis}}

    def test_authorized_routine_needs_no_question(self):
        out = self.run_case({"id": "copy", "kind": "routine_step"}, {"id": "save", "kind": "routine_step"})
        self.assertEqual(out["status"], "CONTINUE")
        self.assertFalse(out["questions_required"])

    def test_prior_wait_does_not_override_current_resolution(self):
        p = dict(self.packet, historical_wait_files=["WAITING_USER_DECISION.json"], issues=[self.resolution()])
        self.assertEqual(resolve_continuation(p)["status"], "CONTINUE")

    def test_scoped_classification_is_not_empirical_fact(self):
        issue = self.resolution("dropdown_classification", basis="user_classification")
        issue["resolution"]["value"] = "短期掉签-余额不足未及时续费"
        out = self.run_case(issue)
        self.assertEqual(out["resolved"][0]["resolution"]["basis"], "user_classification")
        with self.assertRaises(ValueError):
            self.run_case(self.resolution("actual_fact", basis="observed_fact"))

    def test_actual_current_source_can_resolve_fact(self):
        self.assertEqual(self.run_case(self.resolution("actual_fact", "observed_source", "observed_fact"))["status"], "CONTINUE")

    def test_wrong_owner_document_period_rejected(self):
        for key in self.identity:
            issue = self.resolution()
            issue["resolution"]["scope"][key] = "different"
            with self.assertRaises(ValueError):
                self.run_case(issue)

    def test_standing_rule_can_span_periods_current_fact_cannot(self):
        issue = self.resolution()
        del issue["resolution"]["scope"]["period"]
        self.assertEqual(self.run_case(issue)["status"], "CONTINUE")
        issue["kind"] = "actual_fact"
        issue["resolution"].update(source="observed_source", basis="observed_fact")
        with self.assertRaises(ValueError):
            self.run_case(issue)

    def test_technical_failure_is_internal_not_user_confirmation(self):
        out = self.run_case({"id": "clipboard", "kind": "technical_fault"})
        self.assertEqual(out["status"], "INTERNAL_REVIEW")
        self.assertFalse(out["questions_required"])

    def test_lookup_first_then_real_missing_information(self):
        issue = {"id": "actual", "kind": "actual_fact"}
        self.assertEqual(self.run_case(issue)["status"], "INTERNAL_REVIEW")
        issue["bounded_lookup_exhausted"] = True
        self.assertTrue(self.run_case(issue)["questions_required"])

    def test_platform_and_new_scope_not_bypassed(self):
        for kind in ["authentication", "platform_permission", "scope_expansion", "destructive_restore"]:
            out = self.run_case(dict(self.resolution(), kind=kind))
            self.assertTrue(out["questions_required"])

    def test_no_authorization_even_empty_scope_cannot_continue(self):
        for issues in [[], [{"id": "copy", "kind": "routine_step"}]]:
            p = dict(self.packet, workflow_authorized=False, issues=issues)
            self.assertTrue(resolve_continuation(p)["questions_required"])

    def test_missing_proof_and_fabricated_semantics_rejected(self):
        for patch in [{"evidence_ref": ""}, {"value": None}, {"basis": "observed_fact"}, {"source": "assistant_claim"}]:
            issue = self.resolution()
            issue["resolution"].update(patch)
            with self.assertRaises(ValueError):
                self.run_case(issue)

    def test_invalid_packet_and_duplicate_ids_rejected(self):
        for p in [None, {}, dict(self.packet, workflow_authorized="true"), dict(self.packet, authorization_ref="")]:
            with self.assertRaises(ValueError):
                resolve_continuation(p)
        with self.assertRaises(ValueError):
            self.run_case(self.resolution(), self.resolution())

    def test_planner_blocks_internal_issue_but_no_user_question(self):
        req = {"mode": "full_week", "has_verified_period": False, "scope_resolved": True,
               "available_models": ["gpt-6-astra", "gpt-5.6-sol"], "changed_artifacts": ["report"],
               "continuation": dict(self.packet, issues=[{"id": "copy", "kind": "technical_fault"}])}
        p = plan(req, json.loads(POLICY.read_text()))
        self.assertFalse(p["allowed_ui_write"])
        self.assertFalse(p["continuation"]["questions_required"])
        self.assertFalse(p["execution_lanes"]["local_worker_ui_access"])
        req["continuation"]["issues"] = []
        self.assertTrue(plan(req, json.loads(POLICY.read_text()))["allowed_ui_write"])

    def test_profile_rules_cannot_follow_different_owner_or_url(self):
        rules = {"scope": dict(self.identity), "evidence_ref": "user:standing-rule", "values": {"promotion_plan_fallback": 2800}}
        self.assertEqual(scoped_profile_rules({"automation_rules": rules}, self.identity), rules)
        for field in ["owner", "report_url"]:
            self.assertEqual(scoped_profile_rules({"automation_rules": rules}, dict(self.identity, **{field: "other"})), {})
        self.assertEqual(scoped_profile_rules({}, self.identity), {})


if __name__ == "__main__":
    unittest.main()
