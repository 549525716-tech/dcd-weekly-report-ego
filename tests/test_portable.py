"""Synthetic portability checks; never accesses live sites or personal source data."""
import copy
from datetime import date
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("portable_weekly", ROOT / "tools/weekly.py")
w = importlib.util.module_from_spec(spec)
spec.loader.exec_module(w)


class PortableTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.path = self.root / "profile.json"
        w.init_profile("测试同事甲", "https://tenant.feishu.cn/wiki/ColleagueReport001", self.path)
        self.profile = w.load(self.path)

    def test_two_inputs_enable_complete_v2_sources(self):
        self.assertEqual(w.validate(self.profile), [])
        self.assertEqual(self.profile["template"]["daily_vehicle_policy"], "required_source_backed")
        self.assertEqual(set(self.profile["dashboards"]), {"daily_vehicle", "independent_paid", "promotion_income"})
        self.assertEqual(self.profile["browser"]["provider"], "ego-lite")
        self.assertNotIn("monthly_targets", self.profile["documents"])

    def test_new_colleague_cannot_inherit_personal_scopes_or_workspace(self):
        second = self.root / "other.json"
        w.init_profile("测试同事乙", "https://tenant.feishu.cn/wiki/ColleagueReport002", second)
        p = w.load(second)
        self.assertNotEqual(p["files"], self.profile["files"])
        self.assertNotEqual(p["automation_rules"]["scope"], self.profile["automation_rules"]["scope"])

    def test_init_refuses_overwrite(self):
        before = self.path.read_bytes()
        with self.assertRaises(FileExistsError):
            w.init_profile("新同事", "https://tenant.feishu.cn/wiki/Other", self.path)
        self.assertEqual(before, self.path.read_bytes())

    def test_feishu_url_validation(self):
        for url in ("http://tenant.feishu.cn/wiki/x", "https://attacker.test/wiki/x", "https://tenant.feishu.cn.evil.org/wiki/x", "https://tenant.feishu.cn/sheets/x"):
            with self.assertRaises(ValueError):
                w.report_url(url)

    def test_november_first_week_uses_november_target_link(self):
        p = w.plan_run(self.profile, date(2026, 11, 6), date(2026, 10, 30))
        self.assertEqual(p["period"]["report_period_tag"], "11月W1")
        self.assertEqual(p["monthly_targets_source"]["month"], "2026-11")
        self.assertEqual(p["dashboard_windows"]["independent_paid_mtd"], ["2026-11-01", "2026-11-06"])
        self.assertEqual(p["dashboard_windows"]["daily_vehicle_last_month"], ["2026-10-01", "2026-10-31"])

    def test_missing_month_does_not_reuse_old_source_or_stop_unrelated_work(self):
        p = w.plan_run(self.profile, date(2026, 12, 4))
        self.assertIsNone(p["monthly_targets_source"])
        self.assertEqual(p["source_issues"][0]["scope"], "monthly_targets")
        self.assertIn("comparison_excel", p["required"])

    def test_standard_period_rejects_nonfriday_and_nonadjacent_week(self):
        for cutoff, previous in ((date(2026, 11, 6), date(2026, 10, 16)), (date(2026, 11, 7), date(2026, 10, 31))):
            with self.assertRaises(ValueError):
                w.plan_run(self.profile, cutoff, previous)

    def evidence(self):
        return {"source_url": self.profile["documents"]["weekly_report"]["url"],
            "copy_url": "https://tenant.feishu.cn/wiki/CopyReport001", "copy_title": "测试同事甲 11月W1（交付副本）",
            "source_root_id": "RootOriginal", "copy_root_id": "RootCopy", "source_sheet_count": 2,
            "source_sheet_tokens": ["SourceSheetA", "SourceSheetB"],
            "source_revision_before": "v4", "source_revision_after": "v4",
            "observation_ref": "synthetic://not-live", "authorization_ref": "synthetic://authorized",
            "sheet_pairs": [{"source_token": "SourceSheetA", "copy_token": "CopySheetA", "source_revision_before": "v1", "source_revision_after": "v1"},
                            {"source_token": "SourceSheetB", "copy_token": "CopySheetB", "source_revision_before": "v2", "source_revision_after": "v2"}]}

    def bind(self, evidence):
        path = self.root / "evidence.json"
        path.write_text(json.dumps(evidence))
        return w.bind_copy(self.profile, evidence, path)

    def test_copy_rebinds_every_scope_without_changing_original_profile(self):
        p = self.bind(self.evidence())
        url = p["documents"]["weekly_report"]["url"]
        self.assertEqual(p["template"]["source_backed_policy_scope"]["report_url"], url)
        self.assertEqual(p["automation_rules"]["scope"]["report_url"], url)
        self.assertEqual(w.validate(p), [])
        self.assertEqual(self.profile, w.load(self.path))

    def test_copy_rejects_shared_tokens_missing_tables_and_changed_sources(self):
        for mutate in (
            lambda e: e.update(copy_url=e["source_url"]),
            lambda e: e.update(copy_root_id=e["source_root_id"]),
            lambda e: e.update(source_revision_after="changed"),
            lambda e: e["sheet_pairs"][0].update(copy_token="SourceSheetB"),
            lambda e: e["sheet_pairs"][0].update(source_token="SourceSheetB"),
            lambda e: e["sheet_pairs"][0].update(copy_token="CopySheetB"),
            lambda e: e["sheet_pairs"][0].update(source_revision_after="changed"),
            lambda e: e.update(source_sheet_count=3),
            lambda e: e.update(source_sheet_tokens=["SourceSheetA", "OtherSheet"]),
        ):
            e = self.evidence()
            mutate(e)
            with self.assertRaises(ValueError):
                self.bind(e)

    def test_comparison_filters_two_different_owners(self):
        from openpyxl import Workbook, load_workbook
        from build_zhoubao_report import build_report
        inputs = []
        for day, inventory in (("2026-10-30", 10), ("2026-11-06", 15)):
            path = self.root / (day + ".xlsx")
            book = Workbook()
            s = book.active
            s.title = "商户当日数据"
            s.append(["商户ID", "商户全称", "商户简称", "C2负责人", "合作状态", "在售车源数", "在售车均价", "统计日期"])
            s.append(["9001", "合成门店甲", "甲", "测试同事甲", "正常", inventory, 10000, day])
            s.append(["9002", "合成门店乙", "乙", "测试同事乙", "正常", 1000, 10000, day])
            book.save(path)
            book.close()
            inputs.append(path)
        w.verify_snapshot(inputs[0], "测试同事甲", "2026-10-30")
        with self.assertRaises(ValueError):
            w.verify_snapshot(inputs[0], "测试同事甲", "2026-11-06")
        with self.assertRaises(ValueError):
            w.verify_snapshot(inputs[0], "不存在的同事", "2026-10-30")
        result = build_report(None, self.root / "result.xlsx", "测试同事甲", *inputs)
        self.assertEqual(result["last_cars"], 10)
        self.assertEqual(result["curr_cars"], 15)
        other = build_report(None, self.root / "other.xlsx", "测试同事乙", *inputs)
        self.assertEqual(other["last_cars"], 1000)
        self.assertEqual(other["curr_cars"], 1000)

    def test_release_allowlist_does_not_include_private_data(self):
        tree = self.root / "repo"
        tree.mkdir()
        (tree / "README.md").write_text("safe")
        (tree / "report-profile.json").write_text("private")
        (tree / ".runs").mkdir()
        (tree / ".runs/private.json").write_text("private")
        (tree / "config").mkdir()
        (tree / "config/release-files.json").write_text(json.dumps({"files": ["README.md", "config/release-files.json"]}))
        (tree / "docs/outputs").mkdir(parents=True)
        (tree / "docs/outputs/merchant-detail.json").write_text('{"cookie":"private"}')
        self.assertEqual({p.name for p in w.package_files(tree)}, {"README.md", "release-files.json"})
        (tree / "docs/new-private.json").write_text('{"owner":"private"}')
        with self.assertRaises(ValueError):
            w.package_files(tree)

    def test_release_rejects_symlink_and_personal_path(self):
        tree = self.root / "repo"
        tree.mkdir()
        (tree / "README.md").symlink_to(self.path)
        (tree / "config").mkdir()
        (tree / "config/release-files.json").write_text(json.dumps({"files": ["README.md", "config/release-files.json"]}))
        with self.assertRaises(ValueError):
            w.package_files(tree)


if __name__ == "__main__":
    unittest.main()
