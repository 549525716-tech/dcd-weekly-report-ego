#!/usr/bin/env python3
"""Copy-template compatibility and frozen postcheck regressions (stdlib only)."""
from __future__ import annotations

import copy
import hashlib
import tempfile
import unittest
from pathlib import Path

from run_weekly_batch import (
    BatchError,
    _copy_gate,
    _copy_pre_gate,
    _validate_bootstrap_plan,
    _validate_copy_expectations,
)


SECTION_VARIANTS = (
    ("一、车源", "二、商业化", "三、今年未推广商家运营规划", "四、后链路优秀商家案例分享"),
    ("一、车源进度", "二、商业化进度", "三、独立付费专项", "四、后链路优秀商家案例分享"),
    ("一、车源进度", "二、商业化进度", "三、独立付费专项", "四、优秀商家案例"),
)


def copy_intent(counts):
    return {
        "expected_toc_prefix": ["10月W4", "10月W3", "10月W2"],
        "expected_target_heading_count": 1,
        "expected_source_unchanged": True,
        "expected_section_counts": counts,
    }


class CopySectionExpectationsTests(unittest.TestCase):
    def test_complete_supported_sets_are_accepted_unchanged(self):
        for names in SECTION_VARIANTS:
            with self.subTest(names=names):
                intent = copy_intent(dict.fromkeys(names, 1))
                before = copy.deepcopy(intent)
                _validate_copy_expectations("copy_week", intent)
                self.assertEqual(intent, before)

    def test_counts_must_be_integer_one_for_every_section(self):
        for names in SECTION_VARIANTS:
            for name in names:
                for value in (True, False, 1.0, "1", 0, 2, -1, None, [], {}):
                    with self.subTest(names=names, name=name, value=value):
                        counts = dict.fromkeys(names, 1)
                        counts[name] = value
                        with self.assertRaises(BatchError):
                            _validate_copy_expectations("copy_week", copy_intent(counts))

    def test_missing_extra_and_unknown_section_names_fail(self):
        for names in SECTION_VARIANTS:
            for name in names:
                counts = dict.fromkeys(names, 1)
                del counts[name]
                for replacement in (None, "五、其他", name + " "):
                    with self.subTest(names=names, name=name, replacement=replacement):
                        invalid = counts.copy()
                        if replacement is not None:
                            invalid[replacement] = 1
                        with self.assertRaises(BatchError):
                            _validate_copy_expectations("copy_week", copy_intent(invalid))
            with self.subTest(names=names, extra=True), self.assertRaises(BatchError):
                _validate_copy_expectations("copy_week", copy_intent(dict.fromkeys((*names, "五、其他"), 1)))

    def test_mixed_legacy_and_v2_sets_fail(self):
        # Only whole supported sets are compatible; aliases cannot be mixed.
        for legacy_index in range(3):
            for v2_names in SECTION_VARIANTS[1:]:
                names = list(v2_names)
                names[legacy_index] = SECTION_VARIANTS[0][legacy_index]
                with self.subTest(names=names), self.assertRaises(BatchError):
                    _validate_copy_expectations("copy_week", copy_intent(dict.fromkeys(names, 1)))
        legacy_short_case = (*SECTION_VARIANTS[0][:3], SECTION_VARIANTS[2][3])
        with self.assertRaises(BatchError):
            _validate_copy_expectations("copy_week", copy_intent(dict.fromkeys(legacy_short_case, 1)))

    def test_non_mapping_counts_fail(self):
        for counts in (None, [], list(SECTION_VARIANTS[0]), "sections", 1, True):
            with self.subTest(counts=counts), self.assertRaises(BatchError):
                _validate_copy_expectations("copy_week", copy_intent(counts))

    def test_frozen_target_heading_count_must_be_integer_one(self):
        for value in (True, False, 1.0, "1", 0, 2, None):
            intent = copy_intent(dict.fromkeys(SECTION_VARIANTS[0], 1))
            intent["expected_target_heading_count"] = value
            with self.subTest(value=value), self.assertRaises(BatchError):
                _validate_copy_expectations("copy_week", intent)

    def test_precheck_heading_count_must_be_integer_zero(self):
        task = {"intent": copy_intent(dict.fromkeys(SECTION_VARIANTS[0], 1))}
        observation = {"observed_toc_prefix": ["10月W3", "10月W2"], "target_heading_count": 0}
        _copy_pre_gate(task, observation)
        for value in (False, True, 0.0, "0", 1, None):
            with self.subTest(value=value), self.assertRaises(BatchError):
                _copy_pre_gate(task, dict(observation, target_heading_count=value))

    def test_postcheck_heading_and_section_counts_require_integer_one(self):
        for names in SECTION_VARIANTS:
            task = {"intent": copy_intent(dict.fromkeys(names, 1))}
            observation = {
                "observed_toc_prefix": ["10月W4", "10月W3", "10月W2"],
                "target_heading_count": 1, "source_unchanged": True,
                "section_counts": dict.fromkeys(names, 1),
            }
            _copy_gate(task, observation)
            for value in (True, False, 1.0, "1", 0, 2, None):
                with self.subTest(names=names, heading=value), self.assertRaises(BatchError):
                    _copy_gate(task, dict(observation, target_heading_count=value))
                for name in names:
                    counts = dict.fromkeys(names, 1)
                    counts[name] = value
                    with self.subTest(names=names, section=name, value=value), self.assertRaises(BatchError):
                        _copy_gate(task, dict(observation, section_counts=counts))

    def test_postcheck_must_match_the_selected_frozen_set(self):
        for names in SECTION_VARIANTS:
            task = {"intent": copy_intent(dict.fromkeys(names, 1))}
            observation = {
                "observed_toc_prefix": ["10月W4", "10月W3", "10月W2"],
                "target_heading_count": 1,
                "source_unchanged": True,
                "section_counts": dict.fromkeys(names, 1),
            }
            _copy_gate(task, observation)
            invalid_counts = [dict.fromkeys(other, 1) for other in SECTION_VARIANTS if other != names]
            invalid_counts.extend((dict.fromkeys(names[:-1], 1), dict.fromkeys((*names, "五、其他"), 1)))
            for counts in invalid_counts:
                with self.subTest(names=names, observed=counts), self.assertRaisesRegex(BatchError, "section_counts differ"):
                    _copy_gate(task, dict(observation, section_counts=counts))

    def test_bootstrap_validation_supports_each_complete_variant_without_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "template-evidence.txt"
            source.write_text("synthetic frozen template evidence\n", encoding="utf-8")
            for names in SECTION_VARIANTS:
                intent = copy_intent(dict.fromkeys(names, 1))
                intent.update({
                    "task_key": "copy_week", "recipe_id": "weekly_native_copy_v1",
                    "scope": {"url": "https://example.invalid/report", "week": "10月W4", "anchor": "before source"},
                    "source_file": str(source),
                    "expected_source_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                })
                plan = {
                    "schema": "weekly-batch-bootstrap.v1", "run_id": "synthetic-copy",
                    "run_identity": {
                        "owner": "测试负责人", "report_url": "https://example.invalid/report",
                        "source_period": "10月W3", "target_period": "10月W4",
                        "source_cutoff": "2026-10-16", "target_cutoff": "2026-10-23",
                    },
                    "required_task_keys": ["copy_week"],
                    "tasks": [{"task_key": "copy_week", "stage": "copy", "route_key": "fixture/copy", "intent": intent}],
                }
                before = copy.deepcopy(plan)
                with self.subTest(names=names):
                    tasks, keys, identity = _validate_bootstrap_plan(plan, root / "bootstrap.json")
                    self.assertEqual(keys, ["copy_week"])
                    self.assertEqual(tasks[0]["intent"]["expected_section_counts"], dict.fromkeys(names, 1))
                    self.assertEqual(identity, plan["run_identity"])
                    self.assertEqual(plan, before)
                    self.assertEqual(list(root.iterdir()), [source])


if __name__ == "__main__":
    unittest.main()
