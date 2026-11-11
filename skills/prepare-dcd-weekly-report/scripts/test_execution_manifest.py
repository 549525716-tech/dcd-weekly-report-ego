"""Read-only manifest contracts; no workbook authoring or browser actions."""
import hashlib
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from build_zhoubao_report import execution_manifest

HEADERS = ["商户ID", "商户全称", "商户简称", "C2负责人", "上周车源", "本周车源数", "差值", "上周在售车均价", "本周在售车均价"]
ROW = ["m1", "示例商家", "示例", "测试负责人", 2, 0, -2, 12500.25, None]


class Sheet:
    def __init__(self, rows):
        self.rows = rows

    def iter_rows(self, max_col):
        return [[SimpleNamespace(value=v, number_format="General") for v in (row + [None] * max_col)[:max_col]] for row in self.rows]


class Workbook(dict):
    def close(self):
        self.closed = True


class ManifestTests(unittest.TestCase):
    def result(self, rows, owner="测试负责人", cutoff="2026-09-04"):
        wb = Workbook({n: Sheet(rows) for n in ["回捞及新签", "掉签及沉睡"]})
        with tempfile.TemporaryDirectory(prefix="weekly-manifest-test-") as td:
            source = Path(td) / "source.fixture"
            source.write_bytes(b"immutable source")
            with patch("build_zhoubao_report.load_workbook", return_value=wb):
                out = execution_manifest(source, owner, cutoff)
            self.assertEqual(source.read_bytes(), b"immutable source")
            self.assertEqual(out["source_sha256"], hashlib.sha256(b"immutable source").hexdigest())
            self.assertTrue(wb.closed)
            return out["tables"]["dropped_sleeping"]

    def test_actual_header_offset_and_full_payload(self):
        out = self.result([["标题"], [], HEADERS, ROW])
        self.assertEqual(out["source_range"], "A3:I4")
        self.assertEqual(out["rows"], [ROW])
        self.assertEqual(out["native_total_rows"], 2)
        self.assertEqual(out["merchant_ids"], ["m1"])

    def test_header_can_move_and_empty_table_keeps_header(self):
        self.assertEqual(self.result([HEADERS])["source_range"], "A1:I1")
        self.assertEqual(self.result([HEADERS])["values_tsv"], "")

    def test_wrong_owner_rejected(self):
        with self.assertRaisesRegex(ValueError, "owner"):
            self.result([HEADERS, ROW], owner="其他负责人")

    def test_duplicate_id_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            self.result([HEADERS, ROW, ROW])

    def test_blank_row_inside_range_rejected(self):
        with self.assertRaisesRegex(ValueError, "blank ID"):
            self.result([HEADERS, [], ROW])

    def test_missing_or_multiple_header_rejected(self):
        for rows in [[ROW], [HEADERS, ROW, HEADERS]]:
            with self.subTest(rows=rows), self.assertRaisesRegex(ValueError, "header"):
                self.result(rows)

    def test_unresolved_formula_rejected(self):
        row = ROW.copy(); row[7] = "=X1"
        with self.assertRaisesRegex(ValueError, "formula"):
            self.result([HEADERS, row])

    def test_multiline_tsv_keeps_one_record(self):
        import csv, io
        row = ROW.copy(); row[1] = "名称\n第二行\t说明"
        out = self.result([HEADERS, row])
        parsed = list(csv.reader(io.StringIO(out["values_tsv"]), delimiter="\t"))
        self.assertEqual(len(parsed), 1)
        self.assertEqual(parsed[0][1], row[1])

    def inventory_result(self, row):
        wb = Workbook({"回捞及新签": Sheet([HEADERS]), "掉签及沉睡": Sheet([HEADERS, ROW]),
                       "库存下滑≥3": Sheet([["存量下降"], [], HEADERS, row])})
        with tempfile.TemporaryDirectory(prefix="weekly-v2-manifest-") as td:
            source = Path(td) / "source.fixture"
            source.write_bytes(b"immutable source")
            with patch("build_zhoubao_report.load_workbook", return_value=wb):
                return execution_manifest(source, "测试负责人", "2026-10-16",
                                          include_inventory_decline=True)

    def test_v2_includes_real_decline_table_not_dropped_table(self):
        row = ROW.copy(); row[4:7] = [10, 6, -4]
        result = self.inventory_result(row)
        table = result["tables"]["inventory_decline"]
        self.assertEqual(table["source_range"], "A3:I4")
        self.assertEqual(table["rows"][0][4:7], [10, 6, -4])
        self.assertEqual(result["tables"]["dropped_sleeping"]["rows"][0][5], 0)

    def test_v2_decline_rejects_dropped_missing_or_wrong_delta(self):
        for stocks in ([10, 0, -10], [10, 8, -2], [10, 6, -9], [10, None, -4], [10, True, -9]):
            row = ROW.copy(); row[4:7] = stocks
            with self.subTest(stocks=stocks), self.assertRaises(ValueError):
                self.inventory_result(row)


if __name__ == "__main__":
    unittest.main()
