"""Synthetic native-template and actual write-gate regressions; no live I/O."""
import copy
from test_aeolus_date_evidence import synthetic_date_evidence
import hashlib
import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from check_write_intent import check
from commercial_formula_guard import advance_native_date_formula, guard_native_value_write, native_formula_inventory, native_formula_a1, validate_promotion_sources
from weekly_template_v2 import calculate_commercial


def formula(tree=None, tokens=None):
    return {"v": 1, "refs": {"R1": {"type": 256, "col": -2, "colCount": 1, "row": 0, "rowCount": 1}}, "tree": tree or ["R1", "D16", "OB/"], "tokens": tokens or ["R1", "C/16"]}


def cells():
    headers = ["基础消耗目标", "达成消耗", "完成率", "日均消耗", "消耗缺口", "还需日达成消耗", "16日消耗", "还需日增长消耗"]
    rows = [[{"text": h, "attrs": {}} for h in headers], [{"text": "100", "attrs": {}} for _ in headers]]
    for col in (2, 3, 4, 5, 7):
        rows[1][col]["attrs"] = {"data-sheet-formula-id": "f1"}
    rows[1][2]["attrs"]["data-sheet-formula-data"] = json.dumps(formula())
    return rows


def commercial_cells():
    def ref(col, row=0):
        return {"type": 256, "col": col, "colCount": 1, "row": row, "rowCount": 1}
    def f(refs, tree, tokens):
        return {"v": 1, "refs": refs, "tree": tree, "tokens": tokens}
    definitions = {
        "rate": f({"R1": ref(-1), "R2": ref(-2)}, ["R1", "R2", "OB/", "D0", "F:IFERROR:2"], ["CIFERROR(", "R1", "C/", "R2", "C,0)"]),
        "average": formula(),
        "gap": f({"R1": ref(-4), "R2": ref(-3)}, ["R1", "R2", "OB-"], ["R1", "C-", "R2"]),
        "needed": f({"R1": ref(-1)}, ["R1", "D31", "D16", "OB-", "OG1", "OB/"], ["R1", "C/(31-16)"]),
        "growth": f({"R1": ref(-2), "R2": ref(-4)}, ["R1", "R2", "OB-"], ["R1", "C-", "R2"]),
        "sum": f({"R1": ref(0, -4), "R2": ref(0, -2)}, ["R1", "R2", "F:SUM:2"], ["CSUM(", "R1", "C,", "R2", "C)"]),
    }
    rows = []
    for group, header in enumerate(("基础消耗目标", "推广目标", "共计")):
        pair = cells()
        pair[0][0]["text"] = header
        for col, key in ((2, "rate"), (3, "average"), (4, "gap"), (5, "needed"), (7, "growth")):
            pair[1][col]["attrs"] = {"data-sheet-formula-id": key}
            if group == 0:
                pair[1][col]["attrs"]["data-sheet-formula-data"] = json.dumps(definitions[key])
        rows.extend(pair)
    rows[5][0]["attrs"] = {"data-sheet-formula-id": "sum", "data-sheet-formula-data": json.dumps(definitions["sum"])}
    rows[5][1]["attrs"] = {"data-sheet-formula-id": "sum"}
    return rows


class NativeFormulaTests(unittest.TestCase):
    def test_shared_ids_resolve_without_mutating_source(self):
        source = cells()
        before = copy.deepcopy(source)
        result = native_formula_inventory(source)
        self.assertEqual(set(result), {"C2", "D2", "E2", "F2", "H2"})
        result["D2"]["tree"][1] = "D23"
        self.assertEqual(source, before)
        self.assertEqual(result["C2"]["tree"][1], "D16")

    def test_values_only_inputs_not_derived_or_month_targets(self):
        self.assertEqual(guard_native_value_write(cells(), "B2", require_commercial=True)["input_cells"], ["B2"])
        self.assertEqual(guard_native_value_write(cells(), "G1", require_commercial=True)["input_cells"], ["G1"])
        for target in ("B2:H2", "D2", "A2"):
            with self.subTest(target=target), self.assertRaisesRegex(ValueError, "overwrite"):
                guard_native_value_write(cells(), target, require_commercial=True)

    def test_flattened_missing_conflicting_and_out_of_bounds_sources_fail(self):
        flat = cells()
        for cell in flat[1]:
            cell["attrs"] = {}
        with self.assertRaisesRegex(ValueError, "flattened"):
            guard_native_value_write(flat, "B2", require_commercial=True)
        missing = cells()
        del missing[1][2]["attrs"]["data-sheet-formula-data"]
        with self.assertRaisesRegex(ValueError, "missing"):
            native_formula_inventory(missing)
        conflicting = cells()
        conflicting[1][3]["attrs"]["data-sheet-formula-data"] = json.dumps(formula(["R1", "D17", "OB/"], ["R1", "C/17"]))
        with self.assertRaisesRegex(ValueError, "conflicting"):
            native_formula_inventory(conflicting)
        with self.assertRaisesRegex(ValueError, "outside"):
            guard_native_value_write(cells(), "B3")

    def test_date_updates_parse_both_tree_and_tokens(self):
        source = formula()
        changed = advance_native_date_formula(source, "2026-10-16", "2026-10-23")
        self.assertEqual(changed["tree"], ["R1", "D23", "OB/"])
        self.assertEqual(changed["tokens"], ["R1", "C/23"])
        self.assertEqual(source["tree"][1], "D16")
        remaining = formula(["R1", "D31", "D16", "OB-", "OG1", "OB/"], ["R1", "C/(31-16)"])
        changed = advance_native_date_formula(remaining, "2026-10-16", "2026-10-23")
        self.assertEqual(changed["tree"][2], "D23")
        self.assertEqual(changed["refs"], remaining["refs"])
        self.assertEqual(changed["tokens"], ["R1", "C/(31-23)"])
        with self.assertRaisesRegex(ValueError, "month-end"):
            advance_native_date_formula(remaining, "2026-10-16", "2026-10-31")

    def test_no_guess_for_unknown_stale_or_cross_month_formula(self):
        for source, old, new in ((formula(tokens=["R1", "C/15"]), "2026-10-16", "2026-10-23"), (formula(), "2026-10-15", "2026-10-23"), (formula(), "2026-10-16", "2026-11-06"), (formula(["R1", "D16", "OB+"], ["R1", "C+16"]), "2026-10-16", "2026-10-23")):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                advance_native_date_formula(source, old, new)


class GateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "manifest.json"

    def tearDown(self):
        self.temp.cleanup()

    def intent(self, target="B2", pointer="/tables/consumption_base", inventory=False):
        payload = {"values_tsv": "150\n"}
        manifest = {"tables": {"consumption_base": payload}}
        if inventory:
            manifest["table_inventory"] = {"consumption": {"block_id": "native-a", "source_cells": cells()}}
        else:
            payload["native_formula_guard"] = {"source_ref": "evidence://original-native-template", "source_cells": cells(), "commercial_table": True}
        self.path.write_text(json.dumps(manifest))
        scope = {"url": "https://example.invalid/report", "week": "10月W4", "anchor": "block:native-a"}
        return {"task_key": "values_base", "recipe_id": "sheet_values_v1", "phase": "preflight", "scope": scope, "observed_scope": dict(scope), "source_file": str(self.path), "expected_source_sha256": hashlib.sha256(self.path.read_bytes()).hexdigest(), "payload_pointer": pointer, "target_range": target, "transport": "session_explicit_paste", "text_format": "tsv", "clipboard_text": "150\n"}

    def test_gate_input_passes_original_formula_is_blocked(self):
        self.assertEqual(check(self.intent()), [])
        for inventory in (False, True):
            intent = self.intent("D2", inventory=inventory)
            self.assertTrue(any("native formula" in e for e in check(intent)))
            intent.update(phase="postcheck", observed_values=[["150"]], observed_result_ref="ui://readback")
            self.assertTrue(any("native formula" in e for e in check(intent)))

    def test_string_pointer_cannot_bypass_parent_guard(self):
        self.assertTrue(any("native formula" in e for e in check(self.intent("D2", "/tables/consumption_base/values_tsv"))))

    def test_missing_commercial_source_guard_fails_closed(self):
        intent = self.intent()
        self.path.write_text(json.dumps({"tables": {"consumption_base": {"values_tsv": "150\n"}}}))
        intent["expected_source_sha256"] = hashlib.sha256(self.path.read_bytes()).hexdigest()
        self.assertTrue(any("require a frozen original" in e for e in check(intent)))

    def restore_intent(self):
        intent = self.intent(target="B2:H2")
        ref = "evidence://original-native-template"
        row = ["150", "=IFERROR(B2/A2,0)", "=B2/23", "=A2-B2", "=E2/(31-23)", "12", "=F2-D2"]
        entry = {"values_tsv": "\t".join(row) + "\n", "native_formula_guard": {"source_ref": ref, "source_cells": commercial_cells(), "commercial_table": True}, "formula_restore": {"authorization_ref": "user://restore-original-formulas", "source_ref": ref, "date_transition": {"source_cutoff": "2026-10-16", "target_cutoff": "2026-10-23", "cells": ["D2", "F2"]}}}
        manifest = {"cutoff": "2026-10-23", "tables": {"consumption_base": entry}}
        self.path.write_text(json.dumps(manifest))
        intent.update(expected_source_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(), clipboard_text=entry["values_tsv"], column_specs=[{"kind": "number" if col in (0, 5) else "text", "precision": 0} for col in range(7)])
        return intent, manifest, row

    def test_restore_through_existing_values_gate_and_formula_bar_readback(self):
        intent, manifest, row = self.restore_intent()
        self.assertEqual(check(intent), [])
        intent.update(phase="postcheck", observed_values=[row], observed_result_ref="ui://actual-formula-bars")
        self.assertEqual(check(intent), [])
        numeric_only = ["150", "150%", "7", "-50", "-6", "12", "-13"]
        self.assertTrue(any("differ" in e for e in check({**intent, "observed_values": [numeric_only]})))

    def test_restore_requires_authority_source_date_and_exact_formula(self):
        for change in ("numeric", "wrong_ref", "wrong_day", "arbitrary_input", "no_authority", "wrong_source", "wrong_cutoff", "numeric_specs"):
            intent, manifest, row = self.restore_intent()
            entry = manifest["tables"]["consumption_base"]
            if change == "numeric": row[1] = "150%"
            if change == "wrong_ref": row[1] = "=IFERROR(B2/A4,0)"
            if change == "wrong_day": row[2] = "=B2/24"
            if change == "arbitrary_input": row[0] = "=100+50"
            if change == "no_authority": del entry["formula_restore"]["authorization_ref"]
            if change == "wrong_source": entry["formula_restore"]["source_ref"] = "evidence://other"
            if change == "wrong_cutoff": manifest["cutoff"] = "2026-10-24"
            if change == "numeric_specs": intent["column_specs"][1] = {"kind": "number", "precision": 0}
            entry["values_tsv"] = "\t".join(row) + "\n"
            self.path.write_text(json.dumps(manifest))
            intent.update(expected_source_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(), clipboard_text=entry["values_tsv"])
            with self.subTest(change=change):
                self.assertTrue(check(intent))

    def test_month_target_never_restorable_and_tokens_must_match_tree(self):
        intent, manifest, _ = self.restore_intent()
        entry = manifest["tables"]["consumption_base"]
        with self.assertRaisesRegex(ValueError, "readonly month"):
            guard_native_value_write(commercial_cells(), "A6", values=[["=SUM(A2,A4)"]], formula_restore=entry["formula_restore"], source_ref=entry["native_formula_guard"]["source_ref"])
        formulas = native_formula_inventory(commercial_cells())
        self.assertEqual(native_formula_a1(formulas["B6"], "B6"), "=SUM(B2,B4)")
        broken = copy.deepcopy(formulas["C2"])
        broken["tokens"][-1] = "C,99)"
        with self.assertRaisesRegex(ValueError, "tokens disagree"):
            native_formula_a1(broken, "C2")


class MonthTransitionTests(unittest.TestCase):
    setUp = GateTests.setUp
    tearDown = GateTests.tearDown
    intent = GateTests.intent

    def month_intent(self, target="A2", value="262584", source_cells=None):
        intent = self.intent(target)
        snapshot = source_cells or commercial_cells()
        for row in snapshot:
            for cell in row:
                attrs = cell["attrs"]
                if attrs.get("data-sheet-formula-id") in {"average", "needed"} and "data-sheet-formula-data" in attrs:
                    attrs["data-sheet-formula-data"] = json.dumps(advance_native_date_formula(
                        json.loads(attrs["data-sheet-formula-data"]), "2026-10-16", "2026-10-30"))
        evidence = Path(self.temp.name) / "observed-month-source.txt"
        evidence.write_text("synthetic current-month task-table observation")
        ref = "evidence://original-native-template"
        source = {"owner": "owner-a", "month": "2026-11", "source_url": "https://example.invalid/tasks",
                  "sheet": "november", "range": "A8:H8", "evidence_ref": str(evidence),
                  "evidence_sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
                  "targets": {"base": 262584, "promotion": 85279, "total": 347863,
                              "vehicle_month_end": 2490, "vehicle_daily_average": 2308}}
        entry = {"values_tsv": value + "\n", "native_formula_guard": {"source_ref": ref, "source_cutoff": "2026-10-30", "source_cells": snapshot, "commercial_table": source_cells is None},
                 "month_target_transition": {"authorization_ref": "user://month-first-source-backed-targets", "source_ref": ref,
                     "source_cutoff": "2026-10-30", "target_cutoff": "2026-11-06", "owner": "owner-a", "target_month": "2026-11", "cells": [target]}}
        manifest = {"owner": "owner-a", "cutoff": "2026-11-06", "month_target_source": source, "tables": {"consumption_base": entry}}
        if source_cells is not None:
            manifest["tables"] = {"vehicle_targets": entry}
            intent["payload_pointer"] = "/tables/vehicle_targets"
        self.freeze(intent, manifest)
        return intent, manifest, entry

    def freeze(self, intent, manifest):
        self.path.write_text(json.dumps(manifest))
        entry = next(iter(manifest["tables"].values()))
        intent.update(expected_source_sha256=hashlib.sha256(self.path.read_bytes()).hexdigest(), clipboard_text=entry["values_tsv"])

    def test_explicit_month_targets_and_actual_postcheck(self):
        for target, value in (("A2", "262584"), ("A4", "85279")):
            intent, _, _ = self.month_intent(target, value)
            with self.subTest(target=target):
                self.assertEqual(check(intent), [])
                intent.update(phase="postcheck", observed_values=[[value]], observed_result_ref="ui://actual-month-target")
                self.assertEqual(check(intent), [])
                self.assertTrue(check({**intent, "observed_values": [["272869"]]}))

    def test_monthly_and_vehicle_headers_use_exact_source_metric(self):
        for header, value in (("本月推广目标", "85279"), ("本月C2目标", "347863"),
                              ("月末车源增长目标", "2490"), ("日均车源增长目标", "2308")):
            source = [[{"text": header, "attrs": {}}], [{"text": "100", "attrs": {}}]]
            intent, manifest, entry = self.month_intent(value=value, source_cells=source)
            with self.subTest(header=header):
                self.assertEqual(check(intent), [])
                del entry["month_target_transition"]
                self.freeze(intent, manifest)
                self.assertTrue(any("readonly month" in error for error in check(intent)))

    def test_month_source_authority_identity_and_evidence_fail_closed(self):
        changes = ("authority", "source_ref", "owner", "manifest_owner", "source_owner", "source_month", "target_month", "cutoff", "source_cutoff", "guard_source_cutoff", "hash", "evidence", "total", "value", "same_month", "w2", "skipped_month", "cells", "missing_metric", "nonfinite", "formula_target")
        for change in changes:
            intent, manifest, entry = self.month_intent()
            transition, source = entry["month_target_transition"], manifest["month_target_source"]
            if change == "authority": transition["authorization_ref"] = ""
            if change == "source_ref": transition["source_ref"] = "evidence://another-template"
            if change == "owner": transition["owner"] = "other-owner"
            if change == "manifest_owner": manifest["owner"] = "other-owner"
            if change == "source_owner": source["owner"] = "other-owner"
            if change == "source_month": source["month"] = "2026-10"
            if change == "target_month": transition["target_month"] = "2026-10"
            if change == "cutoff": manifest["cutoff"] = "2026-11-07"
            if change == "source_cutoff": transition["source_cutoff"] = "2026-10-23"
            if change == "guard_source_cutoff": del entry["native_formula_guard"]["source_cutoff"]
            if change == "hash": source["evidence_sha256"] = "0" * 64
            if change == "evidence": source["evidence_ref"] = "/no-such-observation"
            if change == "total": source["targets"]["total"] += 1
            if change == "value": entry["values_tsv"] = "262585\n"
            if change == "same_month": transition["source_cutoff"] = entry["native_formula_guard"]["source_cutoff"] = "2026-11-01"
            if change == "w2": transition["target_cutoff"] = manifest["cutoff"] = "2026-11-13"
            if change == "skipped_month": transition["source_cutoff"] = entry["native_formula_guard"]["source_cutoff"] = "2026-09-30"
            if change == "cells": transition["cells"] = ["A4"]
            if change == "missing_metric": del source["targets"]["base"]
            if change == "nonfinite": source["targets"]["base"] = "NaN"
            if change == "formula_target": entry["values_tsv"] = "=262584\n"
            self.freeze(intent, manifest)
            with self.subTest(change=change):
                self.assertTrue(check(intent))

    def test_total_formula_never_becomes_a_writable_target(self):
        for value in ("347863", "=SUM(A2,A4)"):
            intent, manifest, entry = self.month_intent("A6", value)
            entry["formula_restore"] = {"authorization_ref": "user://restore", "source_ref": entry["native_formula_guard"]["source_ref"]}
            self.freeze(intent, manifest)
            self.assertTrue(any("native formulas remain readonly" in error for error in check(intent)))

    def month_formula_intent(self):
        intent, manifest, entry = self.month_intent()
        row = ["150", "=IFERROR(B2/A2,0)", "=B2/6", "=A2-B2", "=E2/(30-6)", "12", "=F2-D2"]
        intent.update(target_range="B2:H2", column_specs=[{"kind": "number" if col in (0, 5) else "text", "precision": 0} for col in range(7)])
        entry["values_tsv"] = "\t".join(row) + "\n"
        entry["month_target_transition"]["cells"] = []
        entry["formula_restore"] = {"authorization_ref": "user://date-update", "source_ref": entry["native_formula_guard"]["source_ref"], "date_transition": {"source_cutoff": "2026-10-30", "target_cutoff": "2026-11-06", "cells": ["D2", "F2"]}}
        self.freeze(intent, manifest)
        return intent, manifest, entry, row

    def test_cross_month_formulas_use_target_month_days_and_exact_formula_bars(self):
        intent, manifest, entry, row = self.month_formula_intent()
        original = copy.deepcopy(entry["native_formula_guard"]["source_cells"])
        self.assertEqual(check(intent), [])
        self.assertEqual(entry["native_formula_guard"]["source_cells"], original)
        intent.update(phase="postcheck", observed_values=[row], observed_result_ref="ui://formula-bars")
        self.assertEqual(check(intent), [])
        self.assertTrue(check({**intent, "observed_values": [["150", "1%", "25", "1", "1", "12", "-24"]]}))
        formulas = native_formula_inventory(original)
        self.assertEqual(native_formula_a1(formulas["A6"], "A6"), "=SUM(A2,A4)")

    def test_cross_month_formula_missing_mismatched_or_partial_transition_fails(self):
        for change in ("missing_month", "missing_date", "partial_date", "stale_formula", "wrong_source_day", "arbitrary_ref", "no_date_cells"):
            intent, manifest, entry, row = self.month_formula_intent()
            if change == "missing_month": del entry["month_target_transition"]
            if change == "missing_date": del entry["formula_restore"]["date_transition"]
            if change == "partial_date": entry["formula_restore"]["date_transition"]["cells"] = ["D2"]
            if change == "stale_formula": row[4] = "=E2/(31-6)"
            if change == "wrong_source_day": entry["formula_restore"]["date_transition"]["source_cutoff"] = "2026-10-23"
            if change == "arbitrary_ref": row[2] = "=B4/6"
            if change == "no_date_cells": entry["formula_restore"]["date_transition"]["cells"] = []
            entry["values_tsv"] = "\t".join(row) + "\n"
            self.freeze(intent, manifest)
            with self.subTest(change=change):
                self.assertTrue(check(intent))

    def test_leap_year_year_boundary_and_stale_source_structure(self):
        for old, new, old_days, new_days in (("2028-01-28", "2028-02-04", 31, 29), ("2026-12-25", "2027-01-01", 31, 31)):
            day = int(old[-2:])
            source = formula(["R1", f"D{old_days}", f"D{day}", "OB-", "OG1", "OB/"], ["R1", f"C/({old_days}-{day})"])
            changed = advance_native_date_formula(source, old, new, allow_month_transition=True)
            self.assertEqual(changed["tokens"], ["R1", f"C/({new_days}-{int(new[-2:])})"])
        source = formula(["R1", "D31", "D30", "OB-", "OG1", "OB/"], ["R1", "C/(31-23)"])
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            advance_native_date_formula(source, "2026-10-30", "2026-11-06", allow_month_transition=True)

    def business_intents(self):
        from datetime import date, timedelta
        from test_weekly_business_contract import fixture
        intent, manifest, entry = self.month_intent()
        business, daily, _ = fixture()
        contract = business["weekly_business_contract"]
        scope = {"url": "https://example.invalid/report", "week": "2026-11-W1", "anchor": "daily"}
        contract.update(owner="owner-a", cutoff="2026-11-06", previous_cutoff="2026-10-30", period=scope["week"], period_key=scope["week"])
        daily_source = contract["daily_vehicle"]["source"]
        daily_source.update(owner="owner-a", window_start="2026-10-01", window_end="2026-11-06",
            rows=[{"date": (date(2026, 10, 1) + timedelta(days=i)).isoformat(), "value": 100} for i in range(37)])
        contract["daily_vehicle"]["target"] = "2308"
        for slot in contract["slots"]:
            slot["scope"] = dict(scope)
        intent["scope"] = {**scope, "anchor": "block:native-a"}
        intent["observed_scope"] = dict(intent["scope"])
        contract["protected_targets"] = [
            {"scope": dict(scope), "cell": "A4", "value": "100", "evidence_ref": "ui://old-daily-target", "table_id": "native-daily"},
            {"scope": dict(intent["scope"]), "cell": "A2", "value": "100", "evidence_ref": "ui://old-base-target", "table_id": "native-a"}]
        manifest["weekly_business_contract"] = contract
        manifest["tables"]["daily"] = {"values_tsv": "100\t0.0\t2208\t100\t0\t100\n"}
        daily.update(scope=scope, source_file=str(self.path), target_table_id="native-daily", table_identity_ref="ui://daily-table")
        intent.update(target_table_id="native-a", table_identity_ref="ui://commercial-table",
            observed_target_table_id="native-a", observed_table_identity_ref="ui://actual-commercial-table")
        self.freeze(intent, manifest)
        daily["expected_source_sha256"] = intent["expected_source_sha256"]
        return intent, daily, manifest

    def test_real_batch_business_protection_accepts_only_source_bound_migration(self):
        from run_weekly_batch import _validate_canonical_consumers
        from weekly_business_contract import validate_business_manifest
        intent, daily, manifest = self.business_intents()
        self.assertEqual(check(intent), [])
        validate_business_manifest(manifest, tasks=[daily, intent])
        tasks = [{"task_key": item["task_key"], "intent": item} for item in (daily, intent)]
        _validate_canonical_consumers(tasks)
        # The same native snapshot and evidence must survive the final runner
        # gate; supplying genuine-shaped synthetic observations is test-only.
        daily_obs = {"observed_scope": daily["scope"], "observed_result_ref": "ui://saved-daily", "observed_values": [["100", "0.0", "2208", "100", "0", "100"]]}
        validate_business_manifest(manifest, tasks=[daily, intent], observations={daily["task_key"]: daily_obs})

    def test_business_migration_cannot_bypass_original_protected_snapshot(self):
        from run_weekly_batch import BatchError, _validate_canonical_consumers
        for change in ("missing_table", "wrong_business_owner", "wrong_business_period", "wrong_previous_cutoff", "old_daily_calculation", "wrong_original_value", "source_hash", "forged_transition", "formula_readback"):
            intent, daily, manifest = self.business_intents()
            contract = manifest["weekly_business_contract"]
            if change == "missing_table": del intent["target_table_id"]
            if change == "wrong_business_owner": contract["owner"] = "another-owner"
            if change == "wrong_business_period": contract["period"] = "2026-11-W2"
            if change == "wrong_previous_cutoff": contract["previous_cutoff"] = "2026-10-23"
            if change == "old_daily_calculation": contract["daily_vehicle"]["target"] = "200"
            if change == "wrong_original_value": contract["protected_targets"][1]["value"] = "999"
            if change == "forged_transition": manifest["tables"]["consumption_base"]["values_tsv"] = "999\n"
            if change == "formula_readback":
                contract["slots"].append({"scope": intent["scope"], "cell": "A2", "action": "formula_readback", "table_id": "native-a"})
            self.freeze(intent, manifest)
            daily["expected_source_sha256"] = intent["expected_source_sha256"]
            if change == "source_hash": intent["expected_source_sha256"] = "0" * 64
            with self.subTest(change=change), self.assertRaises(BatchError):
                _validate_canonical_consumers([{"task_key": item["task_key"], "intent": item} for item in (daily, intent)])


class PromotionSourceTests(unittest.TestCase):
    def source(self, independent=False):
        return {"source_kind": "aeolus_independent_paid" if independent else "aeolus_core", "tab": "独立付费管理" if independent else "核心指标", "owner": "owner-a", "cutoff": "2026-10-23", "period_start": "2026-10-01", "value": "200" if independent else "500", "field": "observed revenue field", "dashboard_url": "https://example.invalid/dashboard", "evidence_ref": "ui://source", "date_evidence": synthetic_date_evidence("owner-a")}

    def test_correct_separate_sources_and_no_mutation(self):
        total, independent = self.source(), self.source(True)
        before = copy.deepcopy([total, independent])
        result = validate_promotion_sources(total, independent, "owner-a", "2026-10-23")
        self.assertEqual(result["total_promotion_revenue"], 500)
        self.assertEqual(result["independent_paid_revenue"], 200)
        self.assertEqual([total, independent], before)

    def test_wrong_source_cutoff_owner_and_missing_actual_rejected(self):
        for change in ({"tab": "核心指标"}, {"source_kind": "c2_promotion"}, {"owner": "owner-b"}, {"cutoff": "2026-10-22"}, {"period_start": "2026-09-01"}, {"value": None}, {"value": "NaN"}, {"evidence_ref": ""}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_promotion_sources(self.source(), {**self.source(True), **change}, "owner-a", "2026-10-23")

    def test_revenue_cannot_feed_consumption_calculator(self):
        for source in ("aeolus_core", "aeolus_independent_paid"):
            with self.subTest(source=source), self.assertRaisesRegex(ValueError, "cannot be mixed"):
                calculate_commercial("2026-10-23", {"actual": 100}, {"actual": 200, "source_kind": source})

    def composite(self, **kwargs):
        base = {"actual": "191244.71996331215", "target": "272869", "source_kind": "c2_base_consumption", "scope": "owner-a", "cutoff": "2026-10-23"}
        promotion = {"actual": "82950", "target": "96235", "source_kind": "aeolus_core", "scope": "owner-a", "cutoff": "2026-10-23"}
        override = {"owner": "owner-a", "cutoff": "2026-10-23", "authorization_ref": "user://explicit-composite-confirmation", "promotion_source_kind": "aeolus_core", "total_rule": "base_plus_promotion", "c2_revenue_policy": "separate_source_unchanged"}
        return calculate_commercial("2026-10-23", kwargs.pop("base", base), kwargs.pop("promotion", promotion), total_target="369104", source_scope_override=kwargs.pop("override", override), **kwargs)

    def test_explicit_composite_keeps_total_formula_basis_and_c2_separate(self):
        result = self.composite()
        self.assertEqual(result["rows"][2]["values"][1], Decimal("274194.71996331215"))
        self.assertEqual(result["rows"][2]["values"][0], Decimal("369104"))
        self.assertEqual(result["metric_basis"], "user_authorized_composite_display_not_c2_revenue")
        self.assertIsNone(result["rows"][1]["values"][6])
        with self.assertRaisesRegex(ValueError, "separate table"):
            self.composite(total_actual="282367.74978406727")

    def test_composite_override_is_scoped_not_a_global_mixing_switch(self):
        override = self.composite()["source_scope_override"]
        for changed in ({}, {**override, "owner": "owner-b"}, {**override, "cutoff": "2026-10-22"}, {**override, "authorization_ref": ""}, {**override, "c2_revenue_policy": "overwrite"}, {**override, "extra": "not-authorized"}):
            with self.subTest(override=changed), self.assertRaises(ValueError):
                self.composite(override=changed)
        promotion = {"actual": "82950", "source_kind": "aeolus_core", "scope": "owner-a", "cutoff": "2026-10-23", "weekly": "27475"}
        with self.assertRaisesRegex(ValueError, "weekly delta"):
            self.composite(promotion=promotion)
        promotion.update(weekly_source_kind="aeolus_core", weekly_evidence_ref="ui://same-basis-weekly")
        self.assertEqual(self.composite(promotion=promotion)["rows"][1]["values"][6], 27475)


if __name__ == "__main__":
    unittest.main()
