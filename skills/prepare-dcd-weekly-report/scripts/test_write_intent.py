#!/usr/bin/env python3
"""Unit tests for check_write_intent.py; kept runnable with stdlib only."""
from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from check_write_intent import check


class WriteIntentTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.source = Path(self.temp_dir.name) / "source.txt"
        self.source.write_text("source\n", encoding="utf-8")
        self.digest = hashlib.sha256(self.source.read_bytes()).hexdigest()

    def tearDown(self):
        self.temp_dir.cleanup()

    def base(self, recipe, phase="preflight"):
        scope = {"url": "https://example.invalid/report", "week": "W1", "anchor": "a"}
        return {"task_key": "t", "recipe_id": recipe, "scope": scope, "observed_scope": dict(scope), "phase": phase, "blocked_recipes": [], "source_file": str(self.source), "expected_source_sha256": self.digest}

    def good_values(self):
        manifest = {"tables": {"dropped_sleeping": {"values_tsv": "id\tname\n001\t本人\n002\t下个历史\n"}}}
        self.source.write_text(json.dumps(manifest), encoding="utf-8")
        self.digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        intent = self.base("sheet_values_v1")
        intent.update({"expected_text": "id\tname\n001\t本人\n002\t下个历史\n", "clipboard_text": "id\tname\n001\t本人\n002\t下个历史\n", "text_format": "tsv", "payload_pointer": "/tables/dropped_sleeping/values_tsv", "target_range": "A1:B3", "transport": "session_explicit_paste"})
        return intent

    def assertBad(self, intent, fragment):
        failures = check(intent)
        self.assertTrue(any(fragment in item for item in failures), (fragment, failures))

    def test_values_exact_payload_rectangle_and_native_copy_rejection(self):
        self.assertEqual(check(self.good_values()), [])
        self.assertBad(dict(self.good_values(), clipboard_text="id,name\n001,本人\n002,旧"), "exactly equal")
        self.assertBad(dict(self.good_values(), target_range="A1:C3"), "shape")
        self.assertBad(dict(self.good_values(), transport="native_copy"), "native Copy")
        table_scope = {"sheet": "Frozen", "range": "A1:B3"}
        self.assertBad(dict(self.good_values(), scope=table_scope, observed_scope=dict(table_scope), target_range="C1:D3"), "scope.range")

    def test_expected_text_may_be_omitted_but_clipboard_still_comes_from_manifest(self):
        intent = self.good_values()
        intent.pop("expected_text")
        self.assertEqual(check(intent), [])

    def test_whole_table_closeout_checks_native_total_rows_separately(self):
        rows = "".join(f"{i:03d}\tmerchant-{i}\n" for i in range(1, 21))
        manifest = {"tables": {"dropped_sleeping": {"values_tsv": rows, "native_total_rows": 21}}}
        self.source.write_text(json.dumps(manifest), encoding="utf-8")
        intent = self.base("sheet_values_v1", "postcheck")
        intent["expected_source_sha256"] = hashlib.sha256(self.source.read_bytes()).hexdigest()
        matrix = [line.split("\t") for line in rows.rstrip("\n").split("\n")]
        intent.update({"expected_pointer": "/tables/dropped_sleeping", "expected_text": rows, "text_format": "tsv", "observed_values": matrix, "expected_native_total_rows": 21, "observed_native_total_rows": 49, "whole_table_closeout": True, "observed_result_ref": "ui://values"})
        self.assertBad(intent, "observed_native_total_rows")
        intent["expected_native_total_rows"] = 99
        intent["observed_native_total_rows"] = 99
        self.assertBad(intent, "frozen manifest")
        intent["expected_native_total_rows"] = 21
        intent["whole_table_closeout"] = False
        self.assertEqual(check(intent), [])

    def test_manifest_payload_beats_self_consistent_old_inline_values(self):
        intent = self.good_values()
        intent.update({"expected_text": "old\tdata\n", "clipboard_text": "old\tdata\n"})
        self.assertBad(intent, "frozen manifest")

    def test_tsv_multiline_quoted_cell(self):
        intent = self.good_values()
        text = '001\t"line one\nline two"\n'
        self.source.write_text(json.dumps({"tables": {"dropped_sleeping": {"values_tsv": text}}}), encoding="utf-8")
        intent["expected_source_sha256"] = hashlib.sha256(self.source.read_bytes()).hexdigest()
        intent.update({"expected_text": text, "clipboard_text": text, "text_format": "tsv", "target_range": "A1:B1"})
        self.assertEqual(check(intent), [])

    def test_source_hash_and_scope_are_fresh(self):
        self.assertBad(dict(self.good_values(), expected_source_sha256="0" * 64), "SHA-256")
        scope = {"url": "https://example.invalid/report", "week": "W2", "anchor": "a"}
        self.assertBad(dict(self.good_values(), observed_scope=scope), "scope mismatch")

    def test_structure_menu_and_rows_exact(self):
        intent = self.base("sheet_structure_v1")
        intent.update({"menu_closed_before_selection": True, "selected_row_interval": [20, 22], "menu_row_interval": [20, 22], "target_rows": [20, 22]})
        self.assertEqual(check(intent), [])
        self.assertBad(dict(intent, menu_row_interval=[19, 21]), "exactly equal")
        self.assertBad(dict(intent, menu_closed_before_selection=False), "must be true")

    def test_structure_anchor_mapping_postcheck(self):
        anchors = {"new_title": "W1", "owner": "本人", "next_history": "W-1"}
        intent = self.base("sheet_structure_v1", "postcheck")
        intent.update({"menu_closed_before_selection": True, "selected_row_interval": [1, 3], "menu_row_interval": [1, 3], "target_rows": [1, 3], "expected_anchors": anchors, "observed_anchors": dict(anchors), "observed_result_ref": "ui://structure"})
        # Anchor mapping is part of the postcheck contract in addition to the
        # common observed-result reference.
        self.assertEqual(check(intent), [])
        self.assertBad(dict(intent, observed_anchors=dict(anchors, next_history="wrong")), "anchor mismatch")

    def test_format_drag_and_style_equality(self):
        intent = self.base("sheet_format_v1")
        intent.update({"source_range": "B2:D4", "target_range": "F8:H10", "planned_application": "canvas_drag_release"})
        self.assertEqual(check(intent), [])
        self.assertBad(dict(intent, planned_application="name_box_selection"), "canvas_drag_release")
        post = self.base("sheet_format_v1", "postcheck")
        styles = {"font": "Arial", "weight": "bold", "border": "thin", "wrap": "on", "row_height": "24"}
        post.update({"source_range": "B2:D4", "target_range": "F8:H10", "actual_application": "canvas_drag_release", "expected_styles": styles, "observed_styles": dict(styles), "observed_result_ref": "ui://format"})
        self.assertEqual(check(post), [])
        self.assertBad(dict(post, observed_styles=dict(styles, border="none")), "differ")
        self.assertBad(dict(post, name_box_selected=True), "name-box")

    def test_prose_exact_span_and_postcheck_runs(self):
        intent = self.base("prose_inline_v1")
        current = "本周报告：本人完成回收。"
        intent.update({"current_text": current, "expected_old_text": current, "selected_span_text": "完成回收", "expected_selected_span": "完成回收", "selected_span_start": 7, "selected_span_end": 11, "replacement_text": "完成回收并复盘"})
        self.assertEqual(check(intent), [])
        self.assertBad(dict(intent, current_text="旧版本"), "old text")
        no_offset = dict(intent, selected_span_text="2500", expected_selected_span="2500", replacement_text="新值")
        no_offset.pop("selected_span_start")
        no_offset.pop("selected_span_end")
        self.assertBad(no_offset, "does not occur")
        repeated = dict(intent, current_text="重复 重复", expected_old_text="重复 重复", selected_span_text="重复", expected_selected_span="重复", replacement_text="新值")
        repeated.pop("selected_span_start")
        repeated.pop("selected_span_end")
        self.assertBad(repeated, "multiple times")
        self.assertBad(dict(intent, selected_span_text=current, expected_selected_span=current, selected_span_start=0, selected_span_end=len(current), replacement_text="短"), "full-document")
        post = self.base("prose_inline_v1", "postcheck")
        runs = [{"start": 0, "end": 2, "style": "heading"}]
        post.update({"expected_text": "正文", "observed_text": "正文", "expected_inline_style_runs": runs, "observed_inline_style_runs": list(runs), "observed_result_ref": "ui://prose"})
        self.assertEqual(check(post), [])
        self.assertBad(dict(post, observed_result_ref="clipboard://payload"), "clipboard")
        self.assertBad(dict(post, observed_inline_style_runs=[]), "style runs")
        self.assertBad(dict(post, expected_inline_style_runs=[], observed_inline_style_runs=[]), "style runs")
        self.assertBad(dict(post, expected_inline_style_runs=[{}], observed_inline_style_runs=[{}]), "style runs")

    def test_weekly_native_copy_requires_rich_observation(self):
        intent = self.base("weekly_native_copy_v1")
        intent.update({"rich_feishu_record": True, "source_heading_start": "heading://start", "right_boundary_exclusion": True})
        self.assertEqual(check(intent), [])
        self.assertBad(dict(intent, rich_feishu_record=False), "rich_feishu_record")
        post = self.base("weekly_native_copy_v1", "postcheck")
        post.update({"rich_feishu_record": True, "source_heading_start": "heading://start", "right_boundary_exclusion": True, "observed_result_ref": "ui://rich", "observed_result": {"ref": "ui://rich", "rich_feishu_record": True, "source_heading_start": "heading://start", "right_boundary_exclusion": True, "content_blocks": [{"type": "table"}]}})
        self.assertEqual(check(post), [])
        post["observed_result"]["source_heading_start"] = "heading://other"
        self.assertBad(post, "source_heading_start")
        post["observed_result"]["source_heading_start"] = "heading://start"
        self.assertBad(dict(post, observed_result="plain text"), "rich observed_result")

    def test_blocked_recipe_ignores_target_tab_or_field_changes(self):
        intent = self.good_values()
        intent.update({"blocked_recipes": ["sheet_values_v1"], "scope": {"sheet": "other", "range": "Z1:AA3"}, "observed_scope": {"sheet": "other", "range": "Z1:AA3"}})
        self.assertBad(intent, "blocked")

    def test_normal_multi_transaction_run_passes(self):
        # Distinct intents in one runtime all pass their local gates.
        self.assertEqual(check(self.good_values()), [])
        structure = self.base("sheet_structure_v1")
        structure.update({"menu_closed_before_selection": True, "selected_row_interval": [2, 2], "menu_row_interval": [2, 2], "target_rows": [2, 2]})
        self.assertEqual(check(structure), [])
        fmt = self.base("sheet_format_v1")
        fmt.update({"source_range": "A1:B2", "target_range": "D4:E5", "planned_application": "canvas_drag_release"})
        self.assertEqual(check(fmt), [])

    def test_values_postcheck_allows_display_rounding_but_not_id_drift(self):
        intent = self.base("sheet_values_v1", "postcheck")
        expected = "001\t2500.25\n"
        self.source.write_text(json.dumps({"tables": {"values": {"values_tsv": expected}}}), encoding="utf-8")
        intent["expected_source_sha256"] = hashlib.sha256(self.source.read_bytes()).hexdigest()
        intent.update({"expected_pointer": "/tables/values/values_tsv", "expected_text": expected, "text_format": "tsv", "observed_values": [["001", "2,500.3"]], "column_specs": [{"kind": "text", "precision": 0}, {"kind": "number", "precision": 1}], "observed_result_ref": "ui://values"})
        self.assertEqual(check(intent), [])
        intent["observed_raw_values"] = [["001", "2500.25"]]
        intent["observed_values"][0][1] = "WRONG"
        self.assertBad(intent, "conflicts")
        intent["observed_values"][0][1] = "2,500.3"
        intent["observed_values"][0][0] = "002"
        self.assertBad(intent, "display rules")

    def test_text_without_precision_passes_mixed_display_postcheck_and_preserves_raw_exactness(self):
        expected = "001\t商家\t2500.25\t93.88%\n"
        self.source.write_text(json.dumps({"tables": {"values": {"values_tsv": expected}}}), encoding="utf-8")
        self.digest = hashlib.sha256(self.source.read_bytes()).hexdigest()
        intent = self.base("sheet_values_v1")
        intent.update(payload_pointer="/tables/values", expected_text=expected, clipboard_text=expected,
            text_format="tsv", target_range="A1:D1", transport="session_explicit_paste",
            column_specs=[{"kind": "text"}, {"kind": "text"},
                          {"kind": "number", "precision": 1}, {"kind": "percent", "precision": 2}])
        self.assertEqual(check(intent), [])
        intent.update(phase="postcheck", observed_values=[["001", "商家", "2,500.3", "93.88%"]],
                      observed_result_ref="fixture://mixed-display-text-without-precision")
        self.assertEqual(check(intent), [])
        intent["observed_raw_values"] = [["001", "商家", "2500.25", "93.88%"]]
        self.assertEqual(check(intent), [])
        intent["observed_raw_values"][0][2] = "2500.250"
        self.assertBad(intent, "observed_raw_values differ from the frozen rectangle")
        intent["observed_raw_values"][0][2] = "2500.25"
        intent["observed_values"][0][0] = "1"
        self.assertBad(intent, "display rules")
        self.assertEqual(hashlib.sha256(self.source.read_bytes()).hexdigest(), self.digest)

    def test_text_display_default_requires_strict_strings_and_valid_explicit_precision(self):
        from check_write_intent import _display_cell_equal
        for value in ("001", "商家", "", "=SUM(A2,A4)"):
            self.assertTrue(_display_cell_equal(value, value, {"kind": "text"}))
        for expected, observed in (("001", "1"), ("商家", "商家 "), ("1", 1), (1, 1), (None, None)):
            self.assertFalse(_display_cell_equal(expected, observed, {"kind": "text"}))
        for precision in (None, True, False, -1, 13, 0.0, "0"):
            with self.subTest(precision=precision):
                self.assertFalse(_display_cell_equal("001", "001", {"kind": "text", "precision": precision}))
        self.assertTrue(_display_cell_equal("001", "001", {"kind": "text", "precision": 0}))

    def test_numeric_and_percent_display_still_require_explicit_precision(self):
        from check_write_intent import _display_cell_equal
        for kind, value in (("number", "2500.25"), ("percent", "93.88%")):
            with self.subTest(kind=kind):
                self.assertFalse(_display_cell_equal(value, value, {"kind": kind}))
                self.assertFalse(_display_cell_equal(value, value, {"kind": kind, "precision": None}))
                self.assertTrue(_display_cell_equal(value, value, {"kind": kind, "precision": 2}))

    def test_numeric_blank_matches_only_explicit_source_blank(self):
        intent = self.base("sheet_values_v1", "postcheck")
        expected = "001\t\n"
        self.source.write_text(json.dumps({"tables": {"values": {"values_tsv": expected}}}), encoding="utf-8")
        intent["expected_source_sha256"] = hashlib.sha256(self.source.read_bytes()).hexdigest()
        intent.update({"expected_pointer": "/tables/values/values_tsv", "text_format": "tsv", "observed_values": [["001", ""]], "column_specs": [{"kind": "text", "precision": 0}, {"kind": "number", "precision": 2}], "observed_result_ref": "fixture://numeric-blank"})
        self.assertEqual(check(intent), [])
        for unexpected in ("0", 0, None, " ", "NaN"):
            with self.subTest(unexpected=unexpected):
                intent["observed_values"][0][1] = unexpected
                self.assertBad(intent, "display rules")
        expected = "001\t0\n"
        self.source.write_text(json.dumps({"tables": {"values": {"values_tsv": expected}}}), encoding="utf-8")
        intent["expected_source_sha256"] = hashlib.sha256(self.source.read_bytes()).hexdigest()
        intent["observed_values"][0][1] = ""
        self.assertBad(intent, "display rules")

    def test_values_accounting_parentheses_are_negative_numeric_display_only(self):
        intent = self.base("sheet_values_v1", "postcheck")
        expected = "001\t-5406\n"
        self.source.write_text(json.dumps({"tables": {"values": {"values_tsv": expected}}}), encoding="utf-8")
        intent.update(expected_source_sha256=hashlib.sha256(self.source.read_bytes()).hexdigest(),
            payload_pointer="/tables/values", text_format="tsv",
            observed_values=[["001", "(5406)"]],
            column_specs=[{"kind": "text", "precision": 0}, {"kind": "number", "precision": 0}],
            observed_result_ref="fixture://actual-accounting-display")
        original_source = self.source.read_bytes()
        original_hash = intent["expected_source_sha256"]
        for display in ("(5406)", "(5,406)", "(5,406.00)"):
            with self.subTest(display=display):
                intent["observed_values"][0][1] = display
                self.assertEqual(check(intent), [])
                intent["observed_raw_values"] = [["001", "-5406"]]
                self.assertEqual(check(intent), [])
                intent.pop("observed_raw_values")
        self.assertEqual(self.source.read_bytes(), original_source)
        self.assertEqual(intent["expected_source_sha256"], original_hash)
        for display in ("5406", "(-5406)", "(+5406)", "(54,06)", "((5406))", "(5406)元",
                        "(￥5406)", "(5406%)", "（5406）", " (5406)", "(5406) ", "(5 406)", "(NaN)", "(Infinity)"):
            with self.subTest(rejected=display):
                intent["observed_values"][0][1] = display
                self.assertBad(intent, "display rules")

    def test_accounting_normalization_does_not_change_text_percent_or_sign(self):
        from check_write_intent import _display_cell_equal
        number = {"kind": "number", "precision": 2}
        self.assertTrue(_display_cell_equal("-5406.25", "(5,406.25)", number))
        self.assertFalse(_display_cell_equal("5406", "(5406)", number))
        self.assertFalse(_display_cell_equal("", "(0)", number))
        self.assertFalse(_display_cell_equal("-5406", "(5406)", {"kind": "text", "precision": 0}))
        self.assertFalse(_display_cell_equal("-54%", "(54)%", {"kind": "percent", "precision": 0}))
        self.assertFalse(_display_cell_equal("(5406)", "-5406", number), "Do not normalize the frozen source as display text")

    def test_values_postcheck_rejects_self_consistent_old_payload_and_wrong_scope_range(self):
        fresh = "001\tnew\n"
        self.source.write_text(json.dumps({"tables": {"values": {"values_tsv": fresh}}}), encoding="utf-8")
        intent = self.base("sheet_values_v1", "postcheck")
        intent["expected_source_sha256"] = hashlib.sha256(self.source.read_bytes()).hexdigest()
        table_scope = {"sheet": "Frozen", "range": "A1:B1"}
        intent.update({"scope": table_scope, "observed_scope": dict(table_scope), "expected_pointer": "/tables/values/values_tsv", "expected_text": "001\told\n", "text_format": "tsv", "observed_values": [["001", "old"]], "observed_result_ref": "ui://values"})
        self.assertBad(intent, "frozen manifest")
        intent["expected_text"] = fresh
        intent["observed_values"] = [["001", "new"]]
        intent["target_range"] = "C1:D1"
        self.assertBad(intent, "scope.range")

    def test_values_postcheck_requires_nonclipboard_observation_alongside_source_hash(self):
        fresh = "001\tnew\n"
        self.source.write_text(json.dumps({"tables": {"values": {"values_tsv": fresh}}}), encoding="utf-8")
        intent = self.base("sheet_values_v1", "postcheck")
        intent.update({"expected_source_sha256": hashlib.sha256(self.source.read_bytes()).hexdigest(),
                       "payload_pointer": "/tables/values", "text_format": "tsv",
                       "observed_values": [["001", "new"]], "observed_result_ref": "ui://values"})
        self.assertEqual(check(intent), [])
        intent.pop("observed_result_ref")
        self.assertBad(intent, "observed_result_ref")
        intent["observed_result_ref"] = "clipboard://input"
        self.assertBad(intent, "clipboard input")


if __name__ == "__main__":
    unittest.main()
