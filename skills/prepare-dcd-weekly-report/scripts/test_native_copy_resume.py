"""Portable synthetic native resume safety regressions; no historical run inputs.

Former historical 122/558/73-count cases are now structural assertions against
a generated queue/tree, with commercial/formula contracts from synthetic
business fixtures. Exact private-run counts are not release guarantees.
"""
import copy
import html
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import run_weekly_batch as batch
from check_write_intent import check
from weekly_execution_runtime import RuntimeError_
from weekly_native_resume import (_children, _selected, _project_done_row_deletions,
    _source_native_equal, _receipt_identity, _dom_line_text, _timestamp)
from test_native_resume_integration import NativeResumeFixture


class NativeTableSchemaTests(unittest.TestCase):
    def fixture(self):
        table={"type":"table","parent_id":"page","rows_id":["r1","r2"],"columns_id":["c1","c2"],"cell_set":{}}
        records={"table":{"id":"table","snapshot":table}}
        for r in table["rows_id"]:
            for c in table["columns_id"]:
                cell=r+c
                table["cell_set"][cell]={"block_id":cell,"merge_info":{"row_span":1,"col_span":1}}
                records[cell]={"id":cell,"snapshot":{"type":"table_cell","parent_id":"table","children":[cell+"text"]}}
                records[cell+"text"]={"id":cell+"text","snapshot":{"type":"text","parent_id":cell,"children":[]}}
        return {"recordIds":["table"],"recordMap":records},table

    def test_legacy_grid_dual_schema_and_children_only_walk_the_same_full_tree(self):
        data,table=self.fixture()
        order=["r1c1","r1c2","r2c1","r2c2"]
        table["cell_set"]=dict(reversed(list(table["cell_set"].items())))
        self.assertEqual(_children(data["recordMap"],"table",batch.BatchError),order)
        self.assertEqual(len(_selected(data,batch.BatchError)),9)
        table["children"]=order
        self.assertEqual(len(_selected(data,batch.BatchError)),9)
        for key in ("rows_id","columns_id","cell_set"):table.pop(key)
        self.assertEqual(len(_selected(data,batch.BatchError)),9)

    def test_incomplete_duplicate_conflicting_coordinates_and_wrong_parents_rejected(self):
        changes=[lambda d,t:t["rows_id"].append("r1"),lambda d,t:t["columns_id"].append("c1"),
            lambda d,t:t.pop("rows_id"),lambda d,t:t["cell_set"].pop("r1c1"),
            lambda d,t:t["cell_set"].update(extra=copy.deepcopy(t["cell_set"]["r1c1"])),
            lambda d,t:t["cell_set"]["r1c2"].update(block_id="r1c1"),
            lambda d,t:t.update(children=["r1c2","r1c1","r2c1","r2c2"]),
            lambda d,t:t.update(children=[]),lambda d,t:d["recordMap"]["r1c1"]["snapshot"].update(parent_id="other"),
            lambda d,t:d["recordMap"]["r1c1text"]["snapshot"].update(parent_id="other"),
            lambda d,t:d["recordMap"]["r1c1"]["snapshot"].update(type="text")]
        for change in changes:
            data,table=self.fixture();change(data,table)
            with self.assertRaises(batch.BatchError):_selected(data,batch.BatchError)

    def test_illegal_or_unsupported_merge_never_inferred(self):
        for merge in ({},None,{"row_span":1,"col_span":True},{"row_span":0,"col_span":1},
                      {"row_span":2,"col_span":1},{"row_span":1,"col_span":-1},
                      {"row_span":1,"col_span":1,"unknown":1}):
            data,table=self.fixture();table["cell_set"]["r1c1"]["merge_info"]=merge
            with self.subTest(merge=merge),self.assertRaises(batch.BatchError):_selected(data,batch.BatchError)
        data,table=self.fixture()
        for key in ("rows_id","columns_id","cell_set"):table.pop(key)
        with self.assertRaises(batch.BatchError):_selected(data,batch.BatchError)

    def test_done_deletion_projects_only_exact_rows_from_hashed_actual_receipt(self):
        data, table = self.fixture()
        state = {"run_identity": {"report_url": "https://example.invalid/report", "target_period": "W2", "source_period": "W1"},
                 "tasks": [{"task_key": "delete", "status": "done", "intent": {
                     "recipe_id": "sheet_structure_v1", "operation": "delete_rows", "target_rows": [2, 2], "scope": {"anchor": "table"},
                     "expected_before_native_total_rows": 2, "expected_after_native_total_rows": 1,
                     "expected_row_change": -1, "ui_target_context": {"kind": "native_table", "record_id": "table"}},
                     "postcheck_observation": {}}]}
        with tempfile.TemporaryDirectory() as directory:
            receipt = Path(directory) / "actual.json"
            raw = {"url": "https://example.invalid/report", "headings": ["W2", "W1"],
                   "rows": [{"index": "0", "cells": [{"record": "r1c1"}, {"record": "r1c2"}]}]}
            receipt.write_text(json.dumps(raw))
            state["tasks"][0]["postcheck_observation"]["observed_result_ref"] = str(receipt)
            desc = {"delete": {"path": str(receipt), "sha256": batch._sha256(receipt)}}
            original = copy.deepcopy(data)
            with patch.object(batch, "_postcheck_errors", return_value=[]):
                projected, removed = _project_done_row_deletions(state, data, desc, batch.BatchError)
                self.assertEqual(removed, {"r2c1", "r2c1text", "r2c2", "r2c2text"})
                self.assertEqual(projected["recordMap"]["table"]["snapshot"]["rows_id"], ["r1"])
                self.assertEqual(data, original)
                for changed in ("missing_receipt", "wrong_interval", "not_done", "wrong_survivor", "changed_bytes"):
                    s, d = copy.deepcopy(state), copy.deepcopy(desc)
                    if changed == "missing_receipt": d = {}
                    if changed == "wrong_interval": s["tasks"][0]["intent"]["target_rows"] = [1, 1]
                    if changed == "not_done": s["tasks"][0]["status"] = "failed"
                    if changed in ("wrong_survivor", "changed_bytes"):
                        wrong = copy.deepcopy(raw); wrong["rows"][0]["cells"][0]["record"] = "r2c1"
                        receipt.write_text(json.dumps(wrong))
                        if changed == "wrong_survivor": d["delete"]["sha256"] = batch._sha256(receipt)
                    with self.subTest(changed=changed), self.assertRaises(batch.BatchError):
                        _project_done_row_deletions(s, data, d, batch.BatchError)
                    receipt.write_text(json.dumps(raw))
            with patch.object(batch, "_postcheck_errors", return_value=["invalid receipt"]):
                with self.assertRaises(batch.BatchError):
                    _project_done_row_deletions(state, data, desc, batch.BatchError)

    def serialization_pair(self):
        data = {"recordIds": ["list"], "blockIds": [1], "recordMap": {"list": {"id": "list", "snapshot": {
            "type": "ordered", "parent_id": "page", "children": [], "level": 1,
            "text": {"initialAttributedTexts": {"text": {"0": "same"}, "attribs": {"0": "bold"}, "rows": {}, "cols": {}}}}}}}
        fresh = copy.deepcopy(data); fresh["blockIds"] = [2]
        snapshot = fresh["recordMap"]["list"]["snapshot"]
        snapshot.pop("children"); snapshot.pop("level"); snapshot.update(hidden=False, locked=False, align="")
        snapshot["text"]["initialAttributedTexts"].pop("rows"); snapshot["text"]["initialAttributedTexts"].pop("cols")
        return data, fresh

    def rich(self, data, style="", embedded=None, options=None):
        text = '<ol class="list-number1"><li style="' + style + '">same</li></ol><span data-lark-record-data="' + html.escape(json.dumps(data if embedded is None else embedded), quote=True) + '" data-data-validation="' + html.escape(json.dumps(options or {"type": "list", "formulas": ["是", "否"]}), quote=True) + '"></span>'
        return [{"entries": [{"mimeType": "docx/record", "text": json.dumps(data)}, {"mimeType": "text/html", "text": text}]}]

    def test_native_optional_serialization_requires_full_independent_html_equality(self):
        old, fresh = self.serialization_pair(); before = copy.deepcopy((old, fresh))
        self.assertTrue(_source_native_equal(self.rich(old), self.rich(fresh), old, fresh, batch.BatchError))
        self.assertEqual((old, fresh), before)
        self.assertFalse(_source_native_equal(self.rich(old), self.rich(fresh, style="text-align:right"), old, fresh, batch.BatchError))
        self.assertFalse(_source_native_equal(self.rich(old), self.rich(fresh, options={"type": "list", "formulas": ["否", "是"]}), old, fresh, batch.BatchError))
        with self.assertRaises(batch.BatchError):
            _source_native_equal(self.rich(old), self.rich(fresh, embedded=old), old, fresh, batch.BatchError)
        for field, value in (("level", 2), ("level", True), ("hidden", True), ("hidden", 0), ("locked", True), ("align", "right")):
            changed = copy.deepcopy(fresh); changed["recordMap"]["list"]["snapshot"][field] = value
            with self.subTest(field=field, value=value):
                self.assertFalse(_source_native_equal(self.rich(old), self.rich(changed), old, changed, batch.BatchError))
        for field in ("rows", "cols", "text", "attribs"):
            changed = copy.deepcopy(fresh)
            changed["recordMap"]["list"]["snapshot"]["text"]["initialAttributedTexts"][field] = {"0": "different"}
            self.assertFalse(_source_native_equal(self.rich(old), self.rich(changed), old, changed, batch.BatchError))
        with self.assertRaises(batch.BatchError):
            _source_native_equal(self.rich(old), [{"entries": []}], old, fresh, batch.BatchError)

    def test_receipt_aliases_utc_z_and_real_dom_lines_never_guess_or_trim(self):
        self.assertEqual(_receipt_identity({"record_id": "r", "block_id": "1"}, batch.BatchError), ("r", "1"))
        for bad in ({"record": "x", "record_id": "y"}, {"record": "r", "id": "1", "block_id": "2"}, {"block_id": "1"}):
            with self.assertRaises(batch.BatchError): _receipt_identity(bad, batch.BatchError)
        self.assertEqual(_timestamp("2026-11-08T00:35:42.617Z", batch.BatchError).isoformat(), "2026-11-08T00:35:42.617000+00:00")
        with self.assertRaises(batch.BatchError): _timestamp("2026-11-08T00:35:42", batch.BatchError)
        row = {"record_id": "r", "block_id": "1", "text": "\u200b0.00\u200b", "html": '<div data-record-id="r" data-block-id="1" data-block-type="text"><div class="ace-line" data-node="true"><span data-enter="true">\u200b</span></div><div class="ace-line" data-node="true"><span>0.00</span><span data-enter="true">\u200b</span></div></div>'}
        self.assertEqual(_dom_line_text(row, batch.BatchError), "\n0.00")
        with self.assertRaises(batch.BatchError): _dom_line_text(dict(row, text="wrong"), batch.BatchError)
        with self.assertRaises(batch.BatchError): _dom_line_text(dict(row, record_id="other"), batch.BatchError)


class NativeCopyResumeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="native-projection-test-")
        self.f = NativeResumeFixture(self.temp.name)
        self.f.copied()

    def tearDown(self):
        self.f.invariants()
        self.temp.cleanup()

    def projection(self, review=None, state=None):
        return batch._binding_projection(state or batch._load_state(self.f.state), review or self.f.review())

    def mutate_snapshot(self, mutation):
        review = self.f.review()
        path = Path(review["fresh_snapshot"]["path"])
        snapshot = json.loads(path.read_text())
        mutation(snapshot)
        self.f.save(path.name, snapshot)
        review["fresh_snapshot"] = self.f.desc(path)
        return review

    def test_formal_rebind_accepts_saved_full_name_receipts_and_toc_backed_section_records(self):
        f = self.f
        before = json.loads(f.copy_path.read_text())
        before["content_blocks"] = before.pop("blocks")
        before["toc"] = [{"href": "#" + rid, "text": f.target["recordMap"][rid]["snapshot"].get("text", {}).get("initialAttributedTexts", {}).get("text", {}).get("0", "")}
                         for rid in f.target["recordIds"] if f.target["recordMap"][rid]["snapshot"]["type"].startswith("heading")]
        f.save(f.copy_path.name, before)
        f.sealed_hashes[f.copy_path] = batch._sha256(f.copy_path)
        state = batch._load_state(f.state)
        rows = state["tasks"][0]["postcheck_observation"]["observed_result"]["content_blocks"]
        for row in rows:
            row["record_id"] = row.pop("record"); row["block_id"] = row.pop("id")
            if row["type"] == "heading2":
                row.pop("block_id")
                row["text"] = f.target["recordMap"][row["record_id"]]["snapshot"]["text"]["initialAttributedTexts"]["text"]["0"]
        batch._atomic_save(f.state, state)
        review = f.review()
        for mutation in (lambda r: r[0].update(record="wrong"), lambda r: r[0].update(id="wrong"),
                         lambda r: r[1].update(record_id="unknown"), lambda r: r[1].update(text="wrong")):
            changed = copy.deepcopy(state)
            mutation(changed["tasks"][0]["postcheck_observation"]["observed_result"]["content_blocks"])
            with self.assertRaises(batch.BatchError): self.projection(review, changed)
        self.assertEqual(f.r.rebind(review)["status"], "REBIND_REVIEWED_NO_WRITE")
        after = batch._load_state(f.state)
        self.assertEqual(after["tasks"][0]["postcheck_observation"], state["tasks"][0]["postcheck_observation"])

    def test_projection_preserves_done_pending_frozen_contract_and_sync_targets(self):
        f = self.f
        f.dispatch()
        ticket = f.dispatch(ambiguous=True)
        f.r.audit(ticket, "fixture://settled", True)
        state = batch._load_state(f.state)
        old = copy.deepcopy(state)
        for i in range(2):
            key = "support_" + str(i)
            state["tasks"].append({"task_key": key, "stage": "sync", "status": "outstanding",
                "intent": {"scope": {"sheet": "support", "range": "B2"},
                           "source_file": str(f.manifest_path), "expected_source_sha256": batch._sha256(f.manifest_path),
                           "owner_identity": {"owner": f.identity["owner"], "cell": "A2"}, "target_range": "B2"}})
        locators, _ = self.projection(state=state)
        self.assertEqual(set(locators), {"cell_0", "cell_1", "cell_2", "cell_3"})
        self.assertEqual(state["tasks"][:len(old["tasks"])], old["tasks"])
        f.r.rebind(f.review())
        self.assertEqual(f.r.inspect()["status"], "BLOCKED")
        with self.assertRaises(RuntimeError_):
            f.r.claim(ticket, f.r.inspect()["runtime"]["binding"])

    def test_full_tree_includes_legacy_source_cells(self):
        f = self.f
        source = _selected(f.source, batch.BatchError)
        target = _selected(f.target, batch.BatchError)
        self.assertEqual(len(_children(f.source["recordMap"], "s-table", batch.BatchError)), 4)
        self.assertEqual(set(source) - set(f.source["recordIds"]),
                         {"s-cell-" + str(i) for i in range(4)} | {"s-text-" + str(i) for i in range(4)})
        review = f.review()
        snapshot = json.loads(Path(review["fresh_snapshot"]["path"]).read_text())
        self.assertEqual({r["record_id"] for r in snapshot["records"]}, set(source) | set(target))
        self.projection(review)

    def test_native_dual_zone_preflights_are_canonicalized_to_frozen_contract(self):
        f = self.f
        f.r.rebind(f.review())
        state = batch._load_state(f.state)
        for task in state["tasks"][1:]:
            view = {"current": {**task, "runtime_intent": batch.effective_runtime_intent(task)}}
            intent = view["current"]["runtime_intent"]
            self.assertNotEqual(intent["scope"]["anchor"].split(":")[1], intent["native_table_cell"]["zone_id"])
            obs = f.observation(view)
            canonical = batch._check_observation(task, obs, "preflight")
            self.assertEqual(canonical["scope"], task["intent"]["scope"])
            self.assertEqual(check(canonical), [])
            obs["observed_native_table_cell"]["zone_id"] = task["runtime_locator"]["block_id"]
            with self.assertRaises(batch.BatchError):
                batch._check_observation(task, obs, "preflight")

    def test_sheet_and_prose_locators_preserve_frozen_preflights(self):
        f = self.f
        state = batch._load_state(f.state)
        roots = dict(zip(f.target["recordIds"], map(str, f.target["blockIds"])))
        payload = f.save("mixed.json", {"source_hashes": {str(f.target_path): batch._sha256(f.target_path)},
                                     "tables": {"scalar": {"values_tsv": "100\n"}}})
        extras = []
        for key, recipe, rid in (("sheet", "sheet_values_v1", "t-table"), ("prose", "prose_inline_v1", "t-prose")):
            intent = {"task_key": key, "recipe_id": recipe, "scope": f.scope("block:" + roots[rid]),
                      "source_file": str(payload), "expected_source_sha256": batch._sha256(payload),
                      "ui_target_context": {"block_id": roots[rid], "record_id": rid}}
            if key == "sheet":
                intent.update(target_table_id=roots[rid], target_range="A1", payload_pointer="/tables/scalar",
                              text_format="tsv", transport="session_explicit_paste", table_identity_ref="fixture://frozen-table")
            else:
                intent.update(expected_old_text="本周：旧", expected_selected_span="旧", replacement_text="新",
                              expected_text="本周：新", expected_span_start=3, expected_span_end=4,
                              expected_inline_style_runs=[{"start": 0, "end": 4, "bold": False}],
                              expected_zone_id=roots[rid])
            extras.append({"task_key": key, "stage": "author", "status": "outstanding", "intent": intent})
        state["tasks"] += extras
        review = f.review()
        locators, _ = self.projection(review, state)
        binding = {**review["to_binding"], "epoch": 1, "transition_sha256": "synthetic-projection"}
        for task in extras:
            task.update(runtime_locator=locators[task["task_key"]], runtime_binding=binding)
            i = batch.effective_runtime_intent(task)
            obs = {"task_key": task["task_key"], "observed_scope": i["scope"],
                   "observed_binding": binding, "binding_result_ref": "fixture://binding",
                   "observed_locator": task["runtime_locator"], "locator_result_ref": "fixture://locator"}
            if task["task_key"] == "sheet":
                obs.update(clipboard_text="100\n", observed_target_table_id=i["target_table_id"],
                           observed_table_identity_ref="fixture://table")
            else:
                obs.update(current_text="本周：旧", selected_span_text="旧", selected_span_start=3, selected_span_end=4)
            self.assertEqual(check(batch._check_observation(task, obs, "preflight")), [])
            self.assertEqual(task["intent"]["scope"]["anchor"], "block:" + roots["t-table" if task["task_key"] == "sheet" else "t-prose"])

    def test_wrong_root_type_parent_duplicate_scope_and_binding_rejected(self):
        for mutation in (lambda s: s["roots"].reverse(),
                         lambda s: s["records"][0].update(type="text"),
                         lambda s: s["records"][0].update(parent_record_id="other"),
                         lambda s: s["records"].append(copy.deepcopy(s["records"][0]))):
            with self.assertRaises(batch.BatchError):
                self.projection(self.mutate_snapshot(mutation))
        f = self.f
        f.r.rebind(f.review())
        view = f.r.inspect()
        for field, value in (("observed_binding", {}), ("observed_scope", view["current"]["intent"]["scope"])):
            obs = f.observation(view)
            obs[field] = value
            with self.assertRaises((RuntimeError_, batch.BatchError)):
                f.r.begin(obs)

    def test_all_business_formula_slots_and_six_commercial_roles_survive_canonical_projection(self):
        from test_weekly_business_contract import formula_fixture
        from test_commercial_reporting import WriteGateTests
        doc, intents, observations = formula_fixture()
        path = self.f.save("business-slots.json", doc)
        tasks = []
        binding = {"epoch": 1, "transition_sha256": "synthetic-contract-projection"}
        for intent in intents:
            original_scope = copy.deepcopy(intent["scope"])
            intent.update(source_file=str(path), expected_source_sha256=batch._sha256(path))
            locator = {"native_copy": True, "scope": dict(original_scope, anchor="block:999"), "block_id": "999", "zone_id": None}
            observation = copy.deepcopy(observations[intent["task_key"]])
            observation.update(observed_scope=locator["scope"], observed_binding=binding, binding_result_ref="fixture://binding",
                               observed_locator=locator, locator_result_ref="fixture://locator")
            tasks.append({"task_key": intent["task_key"], "stage": "author", "status": "done", "intent": intent,
                          "runtime_locator": locator, "runtime_binding": binding, "postcheck_observation": observation})
        before = batch._sha256(path)
        batch._validate_canonical_consumers(tasks, final=True)
        tasks[-1]["postcheck_observation"]["observed_formula_cells"]["C4"]["value"] = "0.4"
        with self.assertRaises(batch.BatchError):
            batch._validate_canonical_consumers(tasks, final=True)
        self.assertEqual(batch._sha256(path), before)
        commercial = WriteGateTests()
        commercial.setUp()
        try:
            data, intent = commercial.sheet()
            self.assertEqual(len(data["commercial_consumer_map"]), 6)
            intent.pop("phase"); intent.pop("observed_scope"); intent.pop("clipboard_text")
            locator = {"native_copy": True, "scope": dict(intent["scope"], anchor="block:888"), "block_id": "888", "zone_id": None}
            task = {"task_key": intent["task_key"], "stage": "author", "status": "done", "intent": intent,
                    "runtime_locator": locator, "runtime_binding": binding,
                    "postcheck_observation": {"observed_scope": locator["scope"], "observed_values": [["274194.72"]],
                        "observed_result_ref": "fixture://commercial-readback", "observed_binding": binding,
                        "binding_result_ref": "fixture://binding", "observed_locator": locator, "locator_result_ref": "fixture://locator"}}
            batch._validate_canonical_consumers([task], final=True)
            task["postcheck_observation"]["observed_values"] = [["282367.75"]]
            with self.assertRaises(batch.BatchError):
                batch._validate_canonical_consumers([task], final=True)
        finally:
            commercial.tearDown()

    def test_unsettled_and_stale_capture_cannot_rearm(self):
        ticket = self.f.dispatch(ambiguous=True)
        with self.assertRaisesRegex(RuntimeError_, "unsettled"):
            self.f.r.rebind(self.f.review())
        self.f.r.audit(ticket, "fixture://settled", True)
        review = self.f.review()
        self.f.now += 121
        with self.assertRaisesRegex(RuntimeError_, "stale"):
            self.f.r.rebind(review)
        self.assertEqual(self.f.r.inspect()["status"], "BLOCKED")

    def test_source_descendants_missing_records_and_injected_empty_leaf_rejected(self):
        mutations = [lambda s, field=field, value=value: next(r for r in s["records"] if r["record_id"] == "s-text-0").update({field: value})
                     for field, value in (("type", "wrong"), ("parent_record_id", "wrong"), ("text", "changed history"))]
        mutations += [lambda s: s.update(records=[r for r in s["records"] if r["record_id"] != "s-text-0"]),
                      lambda s: s["records"].append({"record_id": "injected", "block_id": "999999", "zone_id": "999999",
                          "type": "text", "parent_record_id": "t-text-0", "text": "injected"})]
        for mutation in mutations:
            with self.assertRaises(batch.BatchError):
                self.projection(self.mutate_snapshot(mutation))

    def test_segmented_times_require_coverage_consistent_ids_and_final_checkpoint(self):
        changes = [lambda s: s["capture_batches"].reverse(),
                   lambda s: s["capture_batches"][1]["identities"][0].update(zone_id="wrong"),
                   lambda s: s["capture_batches"].pop(),
                   lambda s: s["identity_checkpoint"].update(record_ids=[]),
                   lambda s: s["records"][0].update(observed_at=s["observed_at"]),
                   lambda s: s.pop("capture_batches"),
                   lambda s: s["capture_batches"][0].update(observed_at=datetime.fromtimestamp(self.f.now + 1, timezone.utc).isoformat())]
        self.projection()
        for mutation in changes:
            with self.assertRaises(batch.BatchError):
                self.projection(self.mutate_snapshot(mutation))


if __name__ == "__main__":
    unittest.main()
