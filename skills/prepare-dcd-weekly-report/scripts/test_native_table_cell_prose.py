"""Synthetic bounded-cell regressions; not live browser evidence."""
import copy
from test_aeolus_date_evidence import synthetic_date_evidence
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from check_write_intent import check
from test_update_batch import UpdateBatchFixture
from test_update_runtime import request_for
from weekly_execution_runtime import Runtime
from weekly_business_contract import validate_business_manifest


def native_fixture(root, old="36", final="43", start=0, end=None):
    f = UpdateBatchFixture(root)
    task = f.plan["tasks"][0]
    f.plan["tasks"] = [task]
    f.plan["required_task_keys"] = [task["task_key"]]
    end = len(old) if end is None else end
    cell = {"table_record":"table-record", "cell_record":"table-cell-record", "cell_textblock_record":"textblock-record", "zone_id":"1547",
            "row_index":1, "column_index":1, "source_ref":"fixture://native-before"}
    before = [{"start":0, "end":len(old), "bold":False, "font":"Arial"}]
    after = [{"start":0, "end":len(final), "bold":False, "font":"Arial"}]
    payload = {"native_table_cell":cell, "expected_old_text":old, "expected_selected_span":old[start:end],
               "replacement_text":final, "final_body":old[:start]+final+old[end:],
               "expected_span_start":start, "expected_span_end":end,
               "expected_before_inline_style_runs":before, "expected_inline_style_runs":after}
    payload["expected_inline_style_runs"][0]["end"] = len(payload["final_body"])
    f.source["prose"]["cell"] = payload
    f.write_json(f.source_path, f.source)
    intent = task["intent"]
    for key in ("selected_span_text", "selected_span_start", "selected_span_end"):
        intent.pop(key, None)
    intent.update({k:v for k,v in payload.items() if k != "final_body"})
    intent.update(expected_text=payload["final_body"], expected_zone_id=cell["zone_id"], payload_pointer="/prose/cell",
                  expected_source_sha256=hashlib.sha256(f.source_path.read_bytes()).hexdigest())
    f.write_plan()
    identity = {k:v for k,v in cell.items() if k != "source_ref"}
    common = dict(f.common_observation(task["task_key"]),
                  observed_native_table_cell=dict(identity, cell_count=1, textblock_count=1),
                  native_table_cell_result_ref="fixture://actual-native-cell")
    endpoint = {k:cell[k] for k in ("table_record", "cell_record", "cell_textblock_record", "zone_id")}
    pre = dict(common, current_text=old, selected_span_text=old[start:end], selected_span_start=start, selected_span_end=end,
               observed_before_inline_style_runs=before, cell_selection_result_ref="fixture://actual-selection",
               observed_cell_selection={"range_count":1,"collapsed":start==end,
                 "anchor":dict(endpoint,offset=start), "focus":dict(endpoint,offset=end)})
    post = dict(common, observed_text=payload["final_body"], observed_inline_style_runs=after, observed_result_ref="fixture://saved-cell")
    return f, pre, post


def business_fixture(root, value="43"):
    f, pre, post = native_fixture(root, "36", value)
    intent = f.plan["tasks"][0]["intent"]
    owner, scope = f.identity["owner"], intent["scope"]
    source = {"kind":"aeolus_independent_paid", "owner":owner, "window_start":"2026-10-01", "window_end":"2026-10-09",
              "url":"https://example.invalid/independent", "panel":"独立付费管理", "metric":"独立付费实际", "evidence_ref":"fixture://actual",
              "date_evidence": synthetic_date_evidence(owner, "2026-10-09"),
              "field_inventory":[{"field_id":"actual", "kind":"dynamic", "metric":"actual", "value":value, "evidence_ref":"fixture://actual"}]}
    slot = {"slot_id":"paid", "metric":"independent_paid.actual", "action":"write", "task_key":intent["task_key"],
            "recipe_id":"prose_inline_v1", "scope":scope, "payload_pointer":"/prose/cell",
            "binding":{"whole_text":True,"precision":2,"scale":1}}
    f.source["weekly_business_contract"] = {"schema":"weekly-business-contract.v1", "mode":"amendment", "owner":owner,
        "report_url":scope["url"], "period":scope["week"], "period_key":scope["week"], "cutoff":"2026-10-09", "previous_cutoff":"2026-10-02",
        "authorization_ref":"fixture://authorized", "policies":{"independent_paid":"required_source_backed"}, "required_fields":["independent_paid"],
        "independent_paid":source, "protected_targets":[{"scope":scope,"cell":"A1","value":"100","evidence_ref":"fixture://target"}], "slots":[slot]}
    f.write_json(f.source_path,f.source)
    intent["expected_source_sha256"] = hashlib.sha256(f.source_path.read_bytes()).hexdigest()
    f.write_plan()
    return f, pre, post


class NativeTableCellTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self): self.temp.cleanup()

    def checked(self, f, obs, phase="preflight"):
        intent = dict(f.plan["tasks"][0]["intent"], source_file=str(f.source_path), phase=phase, blocked_recipes=[])
        return check(dict(intent, **{k:v for k,v in obs.items() if k != "task_key"}))

    def test_full_number_classification_blank_and_collapsed_insertion(self):
        for old, final, start, end in [("36","43",0,2),("已做，完成整周目标","已达标",0,9),
                ("","分类",0,0),(" ","分类",0,1),("原", "补",1,1)]:
            with self.subTest(old=old):
                f,pre,post=native_fixture(self.root,old,final,start,end)
                self.assertEqual(self.checked(f,pre),[])
                self.assertEqual(self.checked(f,post,"postcheck"),[])

    def test_missing_or_cross_cell_identity_selection_and_style_are_rejected(self):
        f,pre,post=native_fixture(self.root)
        mutations = [lambda p:p.pop("observed_native_table_cell"),
            lambda p:p["observed_native_table_cell"].update(cell_count=2),
            lambda p:p["observed_native_table_cell"].update(table_record="other"),
            lambda p:p["observed_native_table_cell"].update(cell_record="other"),
            lambda p:p["observed_native_table_cell"].update(cell_count=True),
            lambda p:p["observed_cell_selection"]["focus"].update(cell_textblock_record="other"),
            lambda p:p["observed_cell_selection"]["anchor"].update(zone_id="other"),
            lambda p:p["observed_cell_selection"].update(collapsed=True),
            lambda p:p["observed_cell_selection"].update(range_count=2),
            lambda p:p.update(selected_span_start=1),
            lambda p:p.update(current_text="3636"),
            lambda p:p.update(observed_before_inline_style_runs=[])]
        for mutate in mutations:
            changed=copy.deepcopy(pre); mutate(changed)
            self.assertTrue(self.checked(f,changed))
        changed=copy.deepcopy(post); changed["observed_native_table_cell"]["zone_id"]="other"
        self.assertTrue(self.checked(f,changed,"postcheck"))
        changed=copy.deepcopy(post); changed["observed_inline_style_runs"][0]["bold"]=True
        self.assertTrue(self.checked(f,changed,"postcheck"))

    def test_exception_cannot_be_self_declared_or_remove_document_guard(self):
        f,pre,_=native_fixture(self.root)
        f.plan["tasks"][0]["intent"]["native_table_cell"]=dict(f.plan["tasks"][0]["intent"]["native_table_cell"],table_record="forged")
        self.assertTrue(self.checked(f,pre))
        f,pre,_=native_fixture(self.root)
        f.plan["tasks"][0]["intent"].pop("native_table_cell")
        self.assertTrue(any("full-document" in e for e in self.checked(f,pre)))

    def test_real_runtime_begin_claim_record_and_frozen_source(self):
        f,pre,post=native_fixture(self.root)
        self.assertEqual(f.call("init")[0],0)
        request=self.root/"request.json"; f.write_json(request,request_for(f))
        runtime=Runtime(f.state_path,request)
        ticket=runtime.begin(pre)["ticket"]
        sent=runtime.claim(ticket)
        self.assertEqual(sent["status"],"DISPATCH_ONCE")
        self.assertEqual(sent["action"]["payload"],"43")
        runtime.record(post)
        self.assertEqual(runtime.inspect()["status"],"READY_FOR_FINAL_QA")

    def test_whole_numeric_cell_binding_real_runtime_and_zero(self):
        for value in ("43", "0.00"):
            with self.subTest(value=value), tempfile.TemporaryDirectory() as tmp:
                f, pre, post = business_fixture(Path(tmp), value)
                self.assertEqual(f.call("init")[0],0)
                request=f.root/"request.json"; f.write_json(request,request_for(f))
                runtime=Runtime(f.state_path,request)
                ticket=runtime.begin(pre)["ticket"]
                self.assertEqual(runtime.claim(ticket)["action"]["payload"],value)
                runtime.record(post)
                self.assertEqual(runtime.inspect()["status"],"READY_FOR_FINAL_QA")

    def test_whole_numeric_rejects_mixed_nondecimal_or_unbound_document(self):
        for text in ("43家", "43 44", "43\n", " 43", "4,300", "43%", "NaN", "Infinity", "4e1", "4_3", ""):
            f,_,_=business_fixture(self.root)
            f.source["prose"]["cell"]["final_body"]=text
            with self.subTest(text=text), self.assertRaises(ValueError):
                validate_business_manifest(f.source)
        f,_,post=business_fixture(self.root)
        intent=copy.deepcopy(f.plan["tasks"][0]["intent"])
        intent.pop("native_table_cell")
        with self.assertRaises(ValueError): validate_business_manifest(f.source,tasks=[intent])
        del f.source["prose"]["cell"]["native_table_cell"]
        with self.assertRaises(ValueError): validate_business_manifest(f.source)

    def test_whole_numeric_rejects_wrong_cell_readback_and_binding_overrides(self):
        f,_,post=business_fixture(self.root)
        post["observed_native_table_cell"]["cell_record"]="other"
        with self.assertRaises(ValueError):
            validate_business_manifest(f.source,observations={post["task_key"]:post})
        for changed in ({"whole_text":False}, {"prefix":"x"}, {"scale":0}, {"scale":100}, {"cell":[0,0]}):
            f,_,_=business_fixture(self.root)
            f.source["weekly_business_contract"]["slots"][0]["binding"].update(changed)
            with self.subTest(changed=changed), self.assertRaises(ValueError): validate_business_manifest(f.source)


if __name__ == "__main__": unittest.main()
