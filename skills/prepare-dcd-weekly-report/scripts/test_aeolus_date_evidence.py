"""Synthetic UI captures; these fixtures are never live/source evidence."""
import copy
import base64
import hashlib
import tempfile
import unittest
from pathlib import Path

from aeolus_date_evidence import validate_date_evidence, validate_independent_paid_closeout
from weekly_business_contract import _source
from commercial_formula_guard import validate_promotion_sources

_CAPTURES = tempfile.TemporaryDirectory(prefix="synthetic-aeolus-date-")
_SYNTHETIC_IMAGE = Path(_CAPTURES.name) / "synthetic-not-ui.png"
_SYNTHETIC_IMAGE.write_bytes(base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9ZlWQAAAAASUVORK5CYII="))


def synthetic_date_evidence(owner, end="2026-10-23", start="2026-10-01", text=None):
    excerpt = f"- generic: {owner}\n- generic: 独立付费金额\n- generic: 200"
    if text is None:
        text = ('- tab "独立付费管理" [selected]:\n- generic: 独立付费管理\n'
                f'- generic: 时间\n- generic: {start} ~ {end}\n' + excerpt + '\n')
    raw = text.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    path = Path(_CAPTURES.name) / (digest + ".txt")
    path.write_bytes(raw)
    return {"schema": "aeolus-date-evidence.v1", "role": "current_mtd",
            "raw_ui_path": str(path), "raw_ui_sha256": digest,
            "observation_ref": "fixture://synthetic-tool-observation", "result_excerpt": excerpt,
            "result_scope": "owner_amount_card", "visible_result_capture": {
                "path": str(_SYNTHETIC_IMAGE), "sha256": hashlib.sha256(_SYNTHETIC_IMAGE.read_bytes()).hexdigest(),
                "observation_ref": "fixture://synthetic-image-not-ui"}}


def synthetic_closeout_evidence(evidence):
    path = Path(evidence["raw_ui_path"])
    closeout_path = path.with_suffix(".closeout.txt")
    closeout_path.write_bytes(path.read_bytes())
    return {**evidence, "raw_ui_path": str(closeout_path), "observation_ref": "fixture://separate-closeout-observation"}


class AppliedDateEvidenceTests(unittest.TestCase):
    def source(self, **changes):
        row = {"kind": "aeolus_independent_paid", "owner": "owner-a",
               "window_start": "2026-10-01", "window_end": "2026-10-23",
               "url": "https://example.invalid/paid", "panel": "独立付费管理",
               "metric": "独立付费实际", "evidence_ref": "fixture://synthetic-source",
               "date_evidence": synthetic_date_evidence("owner-a")}
        row.update(changes)
        return row

    def validate(self, row):
        return _source(row, "owner-a", "2026-10-01", "2026-10-23", "aeolus_independent_paid")

    def test_current_mtd_passes_without_mutation(self):
        row = self.source()
        original = copy.deepcopy(row)
        self.validate(row)
        self.assertEqual(row, original)

    def test_missing_evidence_and_literal_or_wrong_hash_rejected(self):
        for evidence in (None, {}, {**synthetic_date_evidence("owner-a"), "raw_ui_sha256": "perl:"},
                         {**synthetic_date_evidence("owner-a"), "raw_ui_sha256": "0" * 64}):
            with self.subTest(evidence=evidence), self.assertRaises(ValueError):
                self.validate(self.source(date_evidence=evidence))

    def test_history_cannot_be_relabelled_current(self):
        row = self.source(date_evidence=synthetic_date_evidence("owner-a", "2026-09-30", "2026-09-01"))
        with self.assertRaisesRegex(ValueError, "applied global time"):
            self.validate(row)

    def test_future_day_cannot_be_relabelled_cutoff(self):
        row = self.source(date_evidence=synthetic_date_evidence("owner-a", "2026-10-31"))
        with self.assertRaisesRegex(ValueError, "applied global time"):
            self.validate(row)
        with self.assertRaisesRegex(ValueError, "beyond report cutoff"):
            validate_date_evidence(row, owner="owner-a", start="2026-10-01", end="2026-10-31", cutoff="2026-10-23")

    def test_week_day_comparison_not_accepted_by_mtd_consumer(self):
        for role in ("week", "day", "comparison", "unknown"):
            row = self.source()
            row["date_evidence"]["role"] = role
            with self.subTest(role=role), self.assertRaisesRegex(ValueError, "source role"):
                self.validate(row)

    def test_author_summary_and_inputs_not_applied_range(self):
        for raw in ("author verified 2026-10-01 through 2026-10-23 owner-a 200",
                    '- textbox "开始日期": 2026-10-01\n- textbox "结束日期": 2026-10-23'):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "applied global time"):
                self.validate(self.source(date_evidence=synthetic_date_evidence("owner-a", text=raw)))

    def test_query_in_flight_or_date_editor_with_cached_card_rejected(self):
        baseline = Path(synthetic_date_evidence("owner-a")["raw_ui_path"]).read_text()
        for extra in ('- generic: 查询中', '- generic: 加载中', '- textbox "结束日期": 2026-10-24'):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.validate(self.source(date_evidence=synthetic_date_evidence("owner-a", text=baseline + extra)))

    def test_local_chart_range_not_confused_with_global_card(self):
        raw = Path(synthetic_date_evidence("owner-a")["raw_ui_path"]).read_text()
        raw += '- generic: 统计日期\n- generic: 本月 (2026-10-01 ~ 2026-10-31)\n- textbox\n'
        self.validate(self.source(date_evidence=synthetic_date_evidence("owner-a", text=raw)))

    def test_empty_or_wrong_owner_result_and_missing_selected_tab_rejected(self):
        raw = Path(synthetic_date_evidence("owner-a")["raw_ui_path"]).read_text()
        for modified in (raw.replace("owner-a", "owner-b"), raw.replace("- generic: 200", "- generic:"),
                         raw.replace('[selected]', '')):
            with self.subTest(raw=modified), self.assertRaises(ValueError):
                self.validate(self.source(date_evidence=synthetic_date_evidence("owner-a", text=modified)))

    def test_comparison_accepted_only_under_explicit_comparison_role(self):
        evidence = synthetic_date_evidence("owner-a", "2026-09-30", "2026-09-01")
        raw = Path(evidence["raw_ui_path"]).read_text() + "\n- generic: 车商独立付费明细\n"
        evidence = synthetic_date_evidence("owner-a", text=raw)
        evidence.update(result_scope="independent_paid_detail", result_excerpt="- generic: 车商独立付费明细")
        row = self.source(date_evidence=evidence)
        row["date_evidence"]["role"] = "comparison"
        result = validate_date_evidence(row, owner="owner-a", start="2026-09-01", end="2026-09-30",
                                        cutoff="2026-10-23", expected_role="comparison")
        self.assertEqual(result["role"], "comparison")

    def test_paired_promotion_consumer_enforces_raw_evidence(self):
        total = {"source_kind": "aeolus_core", "tab": "核心指标", "owner": "owner-a",
                 "period_start": "2026-10-01", "cutoff": "2026-10-23", "value": "500",
                 "field": "promotion", "dashboard_url": "https://example.invalid/core", "evidence_ref": "fixture://core"}
        paid = {**total, "source_kind": "aeolus_independent_paid", "tab": "独立付费管理", "value": "200"}
        with self.assertRaisesRegex(ValueError, "date_evidence"):
            validate_promotion_sources(total, paid, "owner-a", "2026-10-23")
        paid["date_evidence"] = synthetic_date_evidence("owner-a")
        self.assertEqual(validate_promotion_sources(total, paid, "owner-a", "2026-10-23")["independent_paid_revenue"], 200)

    def test_closeout_requires_separate_restored_current_mtd_observation(self):
        row = self.source()
        contract = {"owner": "owner-a", "cutoff": "2026-10-23", "required_fields": ["independent_paid"], "independent_paid": row}
        for evidence in (None, row["date_evidence"], synthetic_date_evidence("owner-a", "2026-09-30", "2026-09-01")):
            with self.subTest(evidence=evidence), self.assertRaises(ValueError):
                validate_independent_paid_closeout(contract, evidence)
        closeout = synthetic_closeout_evidence(row["date_evidence"])
        self.assertEqual(validate_independent_paid_closeout(contract, closeout)["role"], "current_mtd")
        validate_independent_paid_closeout({"required_fields": ["daily_vehicle"]}, None)

    def test_actual_final_ledger_consumes_closeout_evidence(self):
        from test_percent_and_commercial_formula_readback import percent_fixture
        from validate_live_run_ledger import good_fixture, validate
        document, _, observations = percent_fixture()
        ledger = good_fixture()
        ledger.update(weekly_business_manifest=document, weekly_business_readbacks=observations)
        self.assertTrue(any("date_evidence" in error for error in validate(ledger)))
        evidence = synthetic_closeout_evidence(document["weekly_business_contract"]["independent_paid"]["date_evidence"])
        ledger["independent_paid_closeout_date_evidence"] = evidence
        self.assertFalse(any("weekly business final QA" in error for error in validate(ledger)))

    def test_closeout_rejects_changed_ref_same_file_and_symlink_alias(self):
        row = self.source()
        contract = {"owner": "owner-a", "cutoff": "2026-10-23", "required_fields": ["independent_paid"], "independent_paid": row}
        evidence = {**row["date_evidence"], "observation_ref": "fixture://changed-ref-only"}
        with self.assertRaisesRegex(ValueError, "separate immutable"):
            validate_independent_paid_closeout(contract, evidence)
        alias = Path(_CAPTURES.name) / "initial-ui-alias.txt"
        alias.symlink_to(evidence["raw_ui_path"])
        evidence["raw_ui_path"] = str(alias)
        with self.assertRaisesRegex(ValueError, "separate immutable"):
            validate_independent_paid_closeout(contract, evidence)
        separate = synthetic_closeout_evidence(row["date_evidence"])
        self.assertEqual(separate["raw_ui_sha256"], row["date_evidence"]["raw_ui_sha256"])
        validate_independent_paid_closeout(contract, separate)

    def test_missing_or_corrupt_visible_capture_rejected(self):
        for capture in (None, {}, {"path": str(_SYNTHETIC_IMAGE), "sha256": "0" * 64, "observation_ref": "fixture://image"}):
            row = self.source()
            row["date_evidence"]["visible_result_capture"] = capture
            with self.subTest(capture=capture), self.assertRaises(ValueError):
                self.validate(row)

    def test_week_rejects_cached_month_card_but_accepts_targeted_detail_capture(self):
        evidence = synthetic_date_evidence("owner-a", "2026-10-23", "2026-10-19")
        evidence["role"] = "week"
        args = dict(owner="owner-a", start="2026-10-19", end="2026-10-23", cutoff="2026-10-23", expected_role="week")
        with self.assertRaisesRegex(ValueError, "cached monthly card"):
            validate_date_evidence({"date_evidence": evidence}, **args)
        raw = Path(evidence["raw_ui_path"]).read_text() + "\n- generic: 车商独立付费明细\n"
        evidence = synthetic_date_evidence("owner-a", text=raw)
        evidence.update(role="week", result_scope="independent_paid_detail", result_excerpt="- generic: 车商独立付费明细")
        self.assertEqual(validate_date_evidence({"date_evidence": evidence}, **args)["result_scope"], "independent_paid_detail")

    def test_day_single_date_is_exactly_one_day_and_never_mtd(self):
        raw = ('- tab "独立付费管理" [selected]:\n- generic: 时间\n- generic: 2026-10-23\n'
               '- generic: 车商独立付费明细\n')
        evidence = synthetic_date_evidence("owner-a", text=raw)
        evidence.update(role="day", result_scope="independent_paid_detail", result_excerpt="- generic: 车商独立付费明细")
        args = dict(owner="owner-a", start="2026-10-23", end="2026-10-23", cutoff="2026-10-23", expected_role="day")
        self.assertEqual(validate_date_evidence({"date_evidence": evidence}, **args)["window_start"], "2026-10-23")
        with self.assertRaises(ValueError):
            validate_date_evidence({"date_evidence": evidence}, **{**args, "start": "2026-10-22"})
        evidence["role"] = "current_mtd"
        with self.assertRaisesRegex(ValueError, "applied global time"):
            validate_date_evidence({"date_evidence": evidence}, owner="owner-a", start="2026-10-01", end="2026-10-23", cutoff="2026-10-23")


if __name__ == "__main__":
    unittest.main()
