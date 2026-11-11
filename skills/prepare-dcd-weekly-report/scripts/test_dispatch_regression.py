"""Counterexamples for authorization and incomplete standing-rule evidence."""
import copy
import json
import unittest

from plan_weekly_run import POLICY, plan
from resolve_continuation import resolve_continuation, scoped_profile_rules


class DispatchRegressionTests(unittest.TestCase):
    def setUp(self):
        self.identity = {"owner": "测试甲", "report_url": "https://tenant.test/wiki/report", "period": "2026-09-W4"}
        self.continuation = {"identity": self.identity, "workflow_authorized": True,
                             "authorization_ref": "user:run-current-week", "issues": []}
        self.request = {"mode": "full_week", "has_verified_period": False, "scope_resolved": True,
                        "changed_artifacts": ["report"], "available_models": ["gpt-5.6-sol", "gpt-6-astra"]}
        self.policy = json.loads(POLICY.read_text())

    def test_live_request_cannot_omit_continuation_gate(self):
        for mode in ("full_week", "amendment"):
            req = dict(self.request, mode=mode, has_verified_period=mode == "amendment")
            out = plan(req, self.policy)
            self.assertFalse(out["allowed_ui_write"])
            self.assertEqual(out["status"], "BLOCKED")
            self.assertIn("continuation", " ".join(out["blockers"]))

    def test_authorized_routine_needs_no_new_confirmation(self):
        req = dict(self.request, continuation=self.continuation)
        out = plan(req, self.policy)
        self.assertEqual(out["status"], "READY")
        self.assertFalse(out["continuation"]["questions_required"])

    def test_blank_or_collection_resolution_cannot_count_as_known_value(self):
        for value in ("  ", [], {}, [2800], {"pending": True}):
            packet = copy.deepcopy(self.continuation)
            packet["issues"] = [{"id": "amount", "kind": "planned_amount", "resolution": {
                "source": "standing_user_rule", "scope": self.identity, "evidence_ref": "rule:amount",
                "value": value, "basis": "plan"}}]
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolve_continuation(packet)

    def test_nonfinite_and_boolean_planned_amounts_are_not_amounts(self):
        for value in (float("nan"), float("inf"), True, False):
            packet = copy.deepcopy(self.continuation)
            packet["issues"] = [{"id": "amount", "kind": "planned_amount", "resolution": {
                "source": "standing_user_rule", "scope": self.identity, "evidence_ref": "rule:amount",
                "value": value, "basis": "plan"}}]
            with self.subTest(value=value), self.assertRaises(ValueError):
                resolve_continuation(packet)

    def test_zero_plan_is_explicit_and_not_missing(self):
        packet = copy.deepcopy(self.continuation)
        packet["issues"] = [{"id": "amount", "kind": "planned_amount", "resolution": {
            "source": "current_user_instruction", "scope": self.identity, "evidence_ref": "user:zero",
            "value": 0, "basis": "plan"}}]
        self.assertEqual(resolve_continuation(packet)["status"], "CONTINUE")

    def test_unbound_standing_rule_is_not_matched_to_unbound_identity(self):
        profile = {"automation_rules": {"scope": {}, "evidence_ref": "rule:old", "values": {"promotion_plan_fallback": 2800}}}
        with self.assertRaises(ValueError):
            scoped_profile_rules(profile, {})

    def test_malformed_holder_does_not_mean_no_current_controller(self):
        for value in ([], "", 0, False):
            req = dict(self.request, continuation=self.continuation, ui_holder=value)
            with self.subTest(value=value), self.assertRaises(ValueError):
                plan(req, self.policy)


if __name__ == "__main__":
    unittest.main()
