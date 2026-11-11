"""Synthetic failure replays; they do not assert any live webpage persisted."""
import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from check_write_intent import check
from validate_live_run_ledger import good_fixture, validate
from plan_weekly_run import POLICY
from validate_sheet_write_receipt import _good, validate as validate_receipt


class FinalAcceptanceRegressionTests(unittest.TestCase):
    def test_week_code_alone_does_not_validate_time_progress(self):
        data = good_fixture()
        data["target_heading"] = data["target_heading"].replace("90.3%", "99%")
        data["toc_after"][0] = data["target_heading"]
        self.assertTrue(any("time progress" in x for x in validate(data)))

    def test_promotion_duplicates_cannot_disappear_in_set_conversion(self):
        for field in ("canonical_promotion_ids", "report_promotion_ids", "sheet_promotion_ids"):
            data = good_fixture()
            data["action_reconciliation"][field].append("p1")
            self.assertTrue(any("duplicate" in x for x in validate(data)))

    def test_empty_write_record_is_not_completed_full_week(self):
        for value in (None, []):
            data = good_fixture()
            data["paste_transactions"] = value
            self.assertTrue(any("paste_transactions" in x for x in validate(data)))

    def test_qa_requires_independence_dispatch_and_current_revision(self):
        for patch in ({"agent_id": "synthetic-executor"}, {"model": "gpt-5.6-sol"},
                      {"reasoning_effort": "low"}, {"dispatch_ref": ""},
                      {"scope_revision": "old-revision"}, {"status": "partial"}):
            data = good_fixture()
            data["independent_qa"].update(patch)
            self.assertTrue(any("QA" in x for x in validate(data)), patch)
        data = good_fixture()
        data["execution_actors"]["decision_ids"] = ["synthetic-reviewer"]
        self.assertTrue(any("distinct" in x for x in validate(data)))

    def test_inherited_qa_rejects_actual_explicit_override_even_with_null_value(self):
        for key, value in (("model", "inherit"), ("model", "gpt-6-astra"),
                           ("reasoning_effort", "xhigh"), ("model", None)):
            data = good_fixture()
            data["independent_qa"]["spawn_args"][key] = value
            self.assertTrue(any("omitted" in x for x in validate(data)))
        for args in ({}, {"fork_turns": "all"}, None):
            data = good_fixture()
            data["independent_qa"]["spawn_args"] = args
            self.assertTrue(any("bounded session inheritance" in x for x in validate(data)))

    def test_inherited_qa_can_record_observed_or_partially_observed_metadata(self):
        for effort in ("medium", None):
            data = good_fixture()
            data["independent_qa"].update(model="runtime-observed-model", reasoning_effort=effort,
                                           model_metadata_status="observed", model_metadata_ref="synthetic-runtime:qa")
            self.assertEqual(validate(data), [])

    def test_inherited_qa_metadata_claim_needs_actual_reference_not_role_label(self):
        for patch in ({"model_metadata_status": "observed"},
                      {"model_metadata_status": "observed", "model": "inherit", "model_metadata_ref": "synthetic-runtime:qa"},
                      {"model_metadata_status": "observed", "model": "runtime-model", "model_metadata_ref": ""},
                      {"model_metadata_status": "unknown"}):
            data = good_fixture()
            data["independent_qa"].update(patch)
            self.assertTrue(any("QA" in x for x in validate(data)))

    def test_explicit_legacy_qa_policy_remains_supported_without_silent_fallback(self):
        legacy = json.loads(POLICY.read_text())
        legacy["roles"]["independent_qa"].update(model="gpt-6-astra", reasoning_effort="xhigh")
        data = good_fixture()
        data["independent_qa"] = {"agent_id": "synthetic-reviewer", "model": "gpt-6-astra", "reasoning_effort": "xhigh", "status": "PASS",
                                  "dispatch_ref": "synthetic-fixed-dispatch:qa", "evidence_ref": "synthetic-result:qa", "scope_revision": data["scope_revision"]}
        self.assertEqual(validate(data, legacy), [])
        data["independent_qa"]["model"] = "gpt-5.6-sol"
        self.assertTrue(any("configured" in x for x in validate(data, legacy)))

    def test_unrequested_worksheet_or_destination_blocks_acceptance(self):
        data = good_fixture()
        data["scope_review"]["actual_created_worksheets"] = ["unrequested-week"]
        self.assertTrue(any("unrequested" in x for x in validate(data)))
        data = good_fixture()
        data["scope_review"]["actual_destinations"].append("https://example.invalid/other")
        self.assertTrue(any("destinations" in x for x in validate(data)))

    def test_empty_foreground_metadata_is_not_a_match(self):
        data = good_fixture()
        for key in ("active_title", "target_title", "active_url", "target_url"):
            data["paste_transactions"][0][key] = ""
        self.assertTrue(any("identities" in x for x in validate(data)))

    def test_invalid_amount_and_merchant_identity_are_not_missing_zero(self):
        for value in (True, float("nan"), float("inf"), -2800):
            data = good_fixture()
            data["action_reconciliation"]["report_amount_by_id"]["p1"] = value
            data["action_reconciliation"]["sheet_amount_by_id"]["p1"] = value
            self.assertTrue(any("numeric" in x for x in validate(data)))
        for value in (None, True, " "):
            data = good_fixture()
            data["action_reconciliation"]["latest_dropped_ids"] = [value]
            self.assertTrue(any("invalid IDs" in x for x in validate(data)))

    def test_old_receipt_does_not_certify_current_run_or_revision(self):
        data = _good()
        data["saved_at"] = "2026-08-01T10:00:00+08:00"
        data["reloaded_at"] = "2026-08-01T10:00:02+08:00"
        data["readback_at"] = "2026-08-01T10:00:03+08:00"
        self.assertTrue(any("predates" in x for x in validate_receipt(data)))
        data = _good()
        data["observed_context"]["scope_revision"] = "old-revision"
        self.assertTrue(any("context" in x for x in validate_receipt(data)))
        data = _good()
        del data["run_context"]
        self.assertTrue(any("run_context" in x for x in validate_receipt(data)))

    def test_dropdown_amount_is_rejected_even_when_expected_matches_observed(self):
        data = _good()
        data["column_specs"][0] = {"kind": "text", "precision": 0, "allowed_values": ["是", "否", ""]}
        data["frozen_expected"][0][0] = data["observed_after_reload"][0][0] = "2800"
        self.assertTrue(any("value mismatch" in x for x in validate_receipt(data)))
        data["frozen_expected"][0][0] = data["observed_after_reload"][0][0] = "是"
        self.assertEqual(validate_receipt(data), [])

    def test_dropdown_semantics_are_checked_before_paste(self):
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "source.json"
            source.write_text(json.dumps({"table": {"values_tsv": "2800", "native_total_rows": 2}}))
            scope = {"sheet": "https://example.invalid/sheet", "range": "H19"}
            intent = {"task_key": "recovery-plan", "recipe_id": "sheet_values_v1", "phase": "preflight",
                      "scope": scope, "observed_scope": scope, "source_file": str(source),
                      "expected_source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                      "payload_pointer": "/table", "target_range": "H19", "text_format": "tsv",
                      "transport": "session_explicit_paste", "clipboard_text": "2800",
                      "column_specs": [{"kind": "text", "precision": 0, "allowed_values": ["是", "否", ""]}]}
            self.assertTrue(any("allowed_values" in x for x in check(intent)))

    def test_prose_requires_actual_style_coverage_of_plain_text_too(self):
        scope = {"url": "https://example.invalid/report", "week": "9月W4", "anchor": "commercial"}
        run = [{"start": 0, "end": 3, "bold": True}]
        intent = {"task_key": "prose", "recipe_id": "prose_inline_v1", "phase": "postcheck",
                  "scope": scope, "observed_scope": scope, "expected_text": "标题：正文", "observed_text": "标题：正文",
                  "expected_inline_style_runs": run, "observed_inline_style_runs": copy.deepcopy(run),
                  "observed_result_ref": "synthetic://text-readback"}
        self.assertTrue(any("full checked text" in x for x in check(intent)))
        for field in ("expected_inline_style_runs", "observed_inline_style_runs"):
            intent[field].append({"start": 3, "end": 5, "bold": False})
        self.assertEqual(check(intent), [])

    def test_cli_cannot_silently_skip_browser_lifecycle_acceptance(self):
        with tempfile.TemporaryDirectory() as root:
            ledger = Path(root) / "ledger.json"
            ledger.write_text(json.dumps(good_fixture()))
            result = subprocess.run([sys.executable, str(Path(__file__).with_name("validate_live_run_ledger.py")), str(ledger)], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("browser-session-ledger", result.stderr)

    def test_unrelated_or_empty_verified_browser_log_is_not_full_run_proof(self):
        with tempfile.TemporaryDirectory() as root:
            ledger = Path(root) / "ledger.json"
            session = Path(root) / "browser.json"
            ledger.write_text(json.dumps(good_fixture()))
            session.write_text(json.dumps({"state": "VERIFIED", "run_id": "old-run", "scope_revision": "old-revision",
                                           "events": [{"event_id": "v", "kind": "verified"}]}))
            result = subprocess.run([sys.executable, str(Path(__file__).with_name("validate_live_run_ledger.py")), str(ledger),
                                     "--browser-session-ledger", str(session)], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("differs", result.stdout)
            self.assertIn("no verified mutation", result.stdout)


if __name__ == "__main__":
    unittest.main()
