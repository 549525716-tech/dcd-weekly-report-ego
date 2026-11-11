import copy
import unittest
from datetime import date
from decimal import Decimal
from unittest.mock import patch

import weekly_template_v2 as v2


class VehicleTests(unittest.TestCase):
    def test_total_inventory_target_keep(self):
        row = v2.calculate_vehicle(1976, 2050, 2190, 2446)
        self.assertEqual(row["values"], [Decimal(2446), Decimal(2050), Decimal(2050) / Decimal(2446), Decimal(396), Decimal(1976), Decimal(74), Decimal(2190)])
        self.assertEqual(row["target_action"], "keep")

    def test_missing_not_zero(self):
        row = v2.calculate_vehicle(100, 110, None, 20)
        self.assertEqual(row["values"][1], 110)
        self.assertEqual(row["values"][2], Decimal("5.5"))
        self.assertIsNone(row["values"][6])
        self.assertEqual(row["values"][5], 10)

    def test_zero_target_not_division(self):
        self.assertIsNone(v2.calculate_vehicle(10, 11, 10, 0)["values"][2])

    def test_invalid_inventory(self):
        for value in (-1, "NaN", "Infinity", True, "12.5", "bad"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                v2.calculate_vehicle(value, 11, 10, 10)


class CommercialTests(unittest.TestCase):
    def setUp(self):
        self.base = {"target": "3100", "actual": "1600", "daily": "50", "weekly": "700", "scope": "owner-a", "cutoff": "2026-10-16"}
        self.promotion = {"target": "1550", "actual": "800", "daily": "30", "weekly": "350", "scope": "owner-a", "cutoff": "2026-10-16"}

    def run_calc(self, **kwargs):
        kwargs.setdefault("total_target", "4650")
        return v2.calculate_commercial("2026-10-16", self.base, self.promotion, **kwargs)

    def test_three_rows_correct_and_inputs_unmodified(self):
        original = copy.deepcopy([self.base, self.promotion])
        result = self.run_calc(total_actual="2400")
        self.assertEqual(result["remaining_days"], 15)
        self.assertEqual(result["rows"][0]["values"], [Decimal(3100), Decimal(1600), Decimal(1600) / Decimal(3100), Decimal(100), Decimal(1500), Decimal(100), Decimal(50), Decimal(0)])
        self.assertEqual(result["rows"][1]["values"][6], 350)
        self.assertEqual(result["rows"][2]["values"][6], 1050)
        self.assertEqual([r["values"][7] for r in result["rows"]], [0, 0, 0])
        self.assertTrue(all(r["target_action"] == "keep" for r in result["rows"]))
        self.assertEqual(original, [self.base, self.promotion])

    def test_base_daily_changes_do_not_change_h(self):
        before = self.run_calc()["rows"][0]["values"]
        self.base["daily"] = "9999"
        after = self.run_calc()["rows"][0]["values"]
        self.assertNotEqual(before[6], after[6])
        self.assertEqual(before[7], after[7])

    def test_month_end_remaining_not_zero_value(self):
        for row in (self.base, self.promotion):
            row.pop("cutoff")
        result = v2.calculate_commercial("2026-07-31", self.base, self.promotion)
        self.assertEqual(result["remaining_days"], 0)
        self.assertTrue(all(r["values"][5] is None and r["values"][7] is None for r in result["rows"]))

    def test_leap_month_days(self):
        for row in (self.base, self.promotion):
            row.pop("cutoff")
        result = v2.calculate_commercial("2028-02-25", self.base, self.promotion)
        self.assertEqual(result["remaining_days"], 4)

    def test_non_friday_needs_explicit_override(self):
        for row in (self.base, self.promotion):
            row.pop("cutoff")
        with self.assertRaises(ValueError):
            v2.calculate_commercial("2026-10-18", self.base, self.promotion)
        result = v2.calculate_commercial("2026-10-18", self.base, self.promotion, period_override_ref="user-request-123")
        self.assertEqual(result["elapsed_days"], 18)

    def test_old_mixed_h_basis_rejected(self):
        for basis in (None, "daily", "mixed"):
            with self.subTest(basis=basis), self.assertRaises(ValueError):
                self.run_calc(growth_basis=basis)

    def test_conflicting_total_rejected(self):
        with self.assertRaises(ValueError):
            self.run_calc(total_actual=2399)

    def test_null_propagates_and_total_not_replacement(self):
        self.promotion["actual"] = "NULL"
        result = self.run_calc()
        self.assertIsNone(result["rows"][2]["values"][1])
        with self.assertRaises(ValueError):
            self.run_calc(total_actual=2400)

    def test_missing_weekly_does_not_become_mtd_or_zero(self):
        self.base.pop("weekly")
        self.assertIsNone(self.run_calc()["rows"][2]["values"][6])

    def test_decimal_no_binary_rounding(self):
        self.base["actual"], self.promotion["actual"] = "0.1", "0.2"
        self.assertEqual(self.run_calc()["rows"][2]["values"][1], Decimal("0.3"))

    def test_total_target_is_independent_user_value(self):
        output = self.run_calc(total_target="5000")
        result = output["rows"][2]
        self.assertEqual(result["values"][0], 5000)
        self.assertEqual(result["values"][4], 2600)
        self.assertEqual(result["target_action"], "keep")
        self.assertEqual(output["conflicts"][0]["action"], "preserve_and_review")
        absent = self.run_calc(total_target=None)["rows"][2]["values"]
        self.assertIsNone(absent[0])
        self.assertIsNone(absent[4])
        self.assertEqual(absent[1], 2400)

    def test_cutoff_and_scope_mismatch(self):
        self.promotion["cutoff"] = "2026-10-09"
        with self.assertRaises(ValueError):
            self.run_calc()
        self.promotion["cutoff"] = "2026-10-16"
        self.promotion["scope"] = "owner-b"
        with self.assertRaises(ValueError):
            self.run_calc()


class AnnualTests(unittest.TestCase):
    def merchant(self, mid, stock, owner="A", **kwargs):
        return dict(merchant_id=mid, inventory=stock, owner=owner, **kwargs)

    def call(self, baseline, current, **kwargs):
        return v2.annual_unrecovered(baseline, current, "A", kwargs.get("cutoff", "2026-10-16"), kwargs.get("baseline_date", "2025-12-31"))

    def test_only_same_owner_confirmed_zero(self):
        before = [self.merchant(i, 5) for i in range(1, 6)]
        after = [self.merchant(1, 0), self.merchant(2, 1), self.merchant(3, None), self.merchant(4, 0, "B")]
        result = self.call(before, after)
        self.assertEqual([r["merchant_id"] for r in result["unrecovered"]], ["1"])
        self.assertEqual([r["merchant_id"] for r in result["excluded"]], ["4"])
        self.assertEqual([r["merchant_id"] for r in result["unresolved"]], ["3", "5"])

    def test_bad_year_and_dates(self):
        for baseline in ("2026-12-31", "2024-12-31", "2025-12-30"):
            with self.subTest(baseline=baseline), self.assertRaises(ValueError):
                self.call([], [], baseline_date=baseline)
        result = self.call([], [], cutoff="2027-01-01", baseline_date="2026-12-31")
        self.assertEqual(result["baseline_date"], "2026-12-31")

    def test_duplicate_normalized_id(self):
        with self.assertRaises(ValueError):
            self.call([self.merchant("1", 2), self.merchant("1.0", 3)], [])

    def test_missing_id_rejected(self):
        with self.assertRaises(ValueError):
            self.call([self.merchant(None, 2)], [])

    def test_baseline_null_or_zero(self):
        result = self.call([self.merchant(1, "NULL"), self.merchant(2, 0)], [self.merchant(1, 0), self.merchant(2, 0)])
        self.assertEqual(result["unrecovered"], [])
        self.assertEqual(result["unresolved"][0]["reason"], "baseline_inventory_missing")

    def test_record_date_mismatch(self):
        with self.assertRaises(ValueError):
            self.call([self.merchant(1, 5, snapshot_date="2025-12-30")], [self.merchant(1, 0)])

    def test_annual_nine_columns_keep_baseline_prices(self):
        result = self.call([self.merchant(1, 5, name="Old", full_name="Old full", avg_price="10.25")], [self.merchant(1, 0, name="Current", full_name="Current full", avg_price="20.50")])
        values = result["unrecovered"][0]["values"]
        self.assertEqual(values, ["1", "Current full", "Current", "A", 5, 0, -5, Decimal("10.25"), Decimal("20.50")])

    def test_current_owner_missing(self):
        result = self.call([self.merchant(1, 5)], [self.merchant(1, 0, None)])
        self.assertEqual(result["unresolved"][0]["reason"], "current_owner_missing")


class SemanticTests(unittest.TestCase):
    def setUp(self):
        self.target = dict(report_period_key="2026-10-W3", section_path=["一、车源进度", "4、存量下降分析"], anchor="库存下滑≥3", headers=["商户ID", "上周车源", "本周车源"], template_version=2, is_historical=False, target_id="live-block-id")

    def resolve(self, candidates):
        return v2.resolve_semantic_target(candidates, self.target["report_period_key"], self.target["section_path"], self.target["anchor"], self.target["headers"])

    def test_unique_and_no_mutation(self):
        result = self.resolve([self.target])
        self.assertEqual(result, self.target)
        self.assertIsNot(result, self.target)

    def test_missing_duplicate_old_and_history(self):
        for candidates in ([], [self.target, self.target], [dict(self.target, template_version=1)], [dict(self.target, is_historical=True)], [dict(self.target, report_period_key="2026-10-W2")], [dict(self.target, section_path=["四、后链路优秀商家案例分享"])], [dict(self.target, headers=["old"])]) :
            with self.subTest(candidates=candidates), self.assertRaises(ValueError):
                self.resolve(candidates)

    def test_table_still_requires_headers_and_rejects_prose(self):
        for headers in (None, []):
            with self.subTest(headers=headers), self.assertRaises(ValueError):
                v2.resolve_semantic_target([dict(self.target, headers=headers)], self.target["report_period_key"], self.target["section_path"], self.target["anchor"], headers)
        with self.assertRaises(ValueError):
            self.resolve([dict(self.target, kind="prose")])

    def prose_target(self):
        return dict(report_period_key="2026-10-W3", section_path=["一、车源进度", "下周目标规划"], anchor="下周目标规划", headers=None, kind="prose", template_version=2, is_historical=False, target_id="plan-section-six")

    def resolve_prose(self, candidates, headers=None, kind="prose"):
        target = self.prose_target()
        return v2.resolve_semantic_target(candidates, target["report_period_key"], target["section_path"], target["anchor"], headers, kind=kind)

    def test_prose_matches_new_plan_location(self):
        target = self.prose_target()
        result = self.resolve_prose([target])
        self.assertEqual(result["target_id"], "plan-section-six")
        self.assertIsNot(result, target)

    def test_prose_rejects_old_location_history_and_duplicates(self):
        target = self.prose_target()
        candidates = [[], [target, target], [dict(target, section_path=["一、车源进度"])], [dict(target, report_period_key="2026-10-W2")], [dict(target, is_historical=True)], [dict(target, template_version=1)], [dict(target, target_id="")]]
        for candidate in candidates:
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                self.resolve_prose(candidate)

    def test_prose_requires_explicit_kind_and_no_headers(self):
        target = self.prose_target()
        implicit_table = dict(target)
        implicit_table.pop("kind")
        for candidate in (implicit_table, dict(target, kind="table"), dict(target, headers=["not prose"])):
            with self.subTest(candidate=candidate), self.assertRaises(ValueError):
                self.resolve_prose([candidate])
        for headers in ([], ["header"]):
            with self.subTest(headers=headers), self.assertRaises(ValueError):
                self.resolve_prose([target], headers=headers)
        with self.assertRaises(ValueError):
            self.resolve_prose([target], kind="unknown")


class ExtractionTests(unittest.TestCase):
    def test_monthly_new_format_is_not_daily_snapshot(self):
        class Book:
            sheetnames = ["商户本月累计数据"]
            def close(self):
                pass
        with patch("openpyxl.load_workbook", return_value=Book()), self.assertRaises(ValueError):
            v2.extract_snapshot("fixture.xlsx")


if __name__ == "__main__":
    unittest.main()
