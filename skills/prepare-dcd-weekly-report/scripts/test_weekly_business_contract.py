import copy
from test_aeolus_date_evidence import synthetic_date_evidence
import hashlib
import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

from check_write_intent import check
from run_weekly_batch import BatchError, _validate_canonical_consumers, _validate_task_list
from weekly_business_contract import (build_action_plan, calculate_daily_vehicle, enforce_profile_refresh,
    inherit_native_tags, validate_action_plan, validate_business_contract, validate_business_manifest, validate_tag_archive)


def fixture():
    rows = [{"date": (date(2026, 9, 1) + timedelta(days=i)).isoformat(), "value": 100} for i in range(53)]
    source = {"kind": "daily_vehicle_series", "owner": "test-owner", "window_start": "2026-09-01", "window_end": "2026-10-23",
        "url": "https://example.invalid/daily", "panel": "city", "metric": "inventory", "evidence_ref": "fixture://daily-source",
        "metric_basis": "daily_snapshot_total", "rows": rows}
    scope = {"url": "https://example.invalid/report", "week": "2026-10-W4", "anchor": "daily"}
    contract = {"schema": "weekly-business-contract.v1", "mode": "amendment", "owner": "test-owner", "report_url": scope["url"],
        "period": scope["week"], "period_key": scope["week"], "cutoff": "2026-10-23", "previous_cutoff": "2026-10-16",
        "authorization_ref": "fixture://current-request", "policies": {"daily_vehicle": "required_source_backed", "independent_paid": "required_source_backed"},
        "required_fields": ["daily_vehicle"], "daily_vehicle": {"source": source, "target": "200"},
        "protected_targets": [{"scope": scope, "cell": "A4", "value": "200", "evidence_ref": "fixture://target"}], "slots": []}
    values = ["100", "0.5", "100", "100", "0", "100"]
    metrics = ["current_mean", "attainment", "gap", "previous_mean", "week_growth", "previous_month_mean"]
    for col, metric in enumerate(metrics):
        contract["slots"].append({"slot_id": metric, "metric": "daily_vehicle." + metric, "action": "write", "task_key": "daily",
            "recipe_id": "sheet_values_v1", "scope": scope, "target_range": "B4:G4", "payload_pointer": "/tables/daily", "binding": {"cell": [0, col], "precision": 1 if metric == "attainment" else 0}})
    document = {"owner": contract["owner"], "cutoff": contract["cutoff"], "weekly_business_contract": contract,
        "tables": {"daily": {"values_tsv": "\t".join(values) + "\n"}}}
    intent = {"task_key": "daily", "recipe_id": "sheet_values_v1", "scope": scope, "payload_pointer": "/tables/daily",
        "text_format": "tsv", "target_range": "B4:G4", "transport": "session_explicit_paste"}
    observed = {"task_key": "daily", "observed_scope": scope, "observed_result_ref": "fixture://saved-readback", "observed_values": [values]}
    return document, intent, observed


def formula_fixture():
    doc, base_intent, _ = fixture()
    contract = doc["weekly_business_contract"]
    cells = {"target":"A4", "current_mean":"B4", "attainment":"C4", "gap":"D4", "previous_mean":"E4", "week_growth":"F4", "previous_month_mean":"G4"}
    contract["daily_vehicle"]["cells"] = cells
    tasks, observations = [], {}
    for metric, task_key in (("current_mean","current"),("previous_mean","previous"),("previous_month_mean","month")):
        slot = next(s for s in contract["slots"] if s["metric"] == "daily_vehicle."+metric)
        slot.update(task_key=task_key,target_range=cells[metric],payload_pointer="/tables/"+task_key)
        slot["binding"]["cell"]=[0,0]
        doc["tables"][task_key]={"values_tsv":"100\n"}
        intent = dict(base_intent,task_key=task_key,target_range=cells[metric],payload_pointer="/tables/"+task_key)
        tasks.append(intent)
        observations[task_key]={"task_key":task_key,"observed_scope":intent["scope"],"observed_result_ref":"fixture://"+task_key,"observed_values":[["100"]]}
    for metric,formula in (("attainment","=B4/A4"),("gap","=A4-B4"),("week_growth","=B4-E4")):
        slot=next(s for s in contract["slots"] if s["metric"]=="daily_vehicle."+metric)
        slot.update(action="formula_readback",task_key="month",trigger_task_keys=["current","previous","month"],cell=cells[metric],original_formula=formula,formula_source_ref="fixture://native-formula")
        slot.pop("payload_pointer")
        slot.pop("target_range")
    observations["month"]["observed_formula_cells"]={"C4":{"formula":"=B4/A4","value":"0.5"},"D4":{"formula":"=A4-B4","value":"100"},"F4":{"formula":"=B4-E4","value":"0"}}
    return doc,tasks,observations


class DailyAndSlotTests(unittest.TestCase):
    def test_native_formula_positive_path_refreshes_three_inputs_then_reads_derived_slots(self):
        doc,tasks,observations=formula_fixture()
        validate_business_manifest(doc,tasks=tasks,observations=observations)
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"source.json"
            source.write_text(json.dumps(doc))
            wrapped=[]
            for intent in tasks:
                intent.update(source_file=str(source),expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
                wrapped.append({"task_key":intent["task_key"],"intent":intent,"stage":"author","route_key":"ui/values","postcheck_observation":observations[intent["task_key"]]})
                pre=dict(intent,phase="preflight",observed_scope=intent["scope"],blocked_recipes=[],clipboard_text="100\n")
                self.assertEqual(check(pre),[])
                post=dict(intent,phase="postcheck",blocked_recipes=[],**{k:v for k,v in observations[intent["task_key"]].items() if k!="task_key"})
                self.assertEqual(check(post),[])
            _validate_canonical_consumers(wrapped,final=True)

    def test_native_formula_numeric_overwrite_wrong_formula_missing_readback_and_early_read_rejected(self):
        doc,tasks,observations=formula_fixture()
        extra=dict(tasks[0],task_key="overwrite",target_range="C4",payload_pointer="/tables/current")
        with self.assertRaisesRegex(ValueError,"protected native formula"):
            validate_business_manifest(doc,tasks=[*tasks,extra])
        for mutate in (lambda o:o["month"].pop("observed_formula_cells"),
                lambda o:o["month"]["observed_formula_cells"]["C4"].update(formula="0.5"),
                lambda o:o["month"]["observed_formula_cells"]["F4"].update(value="99")):
            changed=copy.deepcopy(observations)
            mutate(changed)
            with self.assertRaises(ValueError):
                validate_business_manifest(doc,tasks=tasks,observations=changed)
        with self.assertRaisesRegex(ValueError,"after the final"):
            validate_business_manifest(doc,tasks=[tasks[2],tasks[0],tasks[1]],observations=observations)
        derived=next(s for s in doc["weekly_business_contract"]["slots"] if s["metric"]=="daily_vehicle.attainment")
        derived.update(action="write",target_range="C4",payload_pointer="/tables/current")
        with self.assertRaisesRegex(ValueError,"must remain formula_readback"):
            validate_business_contract(doc["weekly_business_contract"])

    def test_exact_three_windows_and_growth_not_current_tile(self):
        doc, _, _ = fixture()
        c = doc["weekly_business_contract"]
        for row in c["daily_vehicle"]["source"]["rows"]:
            row["value"] = 200 if row["date"] >= "2026-10-17" else 100
        result = calculate_daily_vehicle(owner=c["owner"], cutoff=c["cutoff"], previous_cutoff=c["previous_cutoff"], **c["daily_vehicle"])
        self.assertEqual(result["metrics"]["previous_mean"], "100")
        self.assertEqual(result["metrics"]["previous_month_mean"], "100")
        self.assertEqual(result["windows"]["current"], ["2026-10-01", "2026-10-23"])
        self.assertNotEqual(result["metrics"]["current_mean"], "200")

    def test_missing_date_missing_value_duplicate_and_rolling_rejected(self):
        for mutate in (lambda s: s["rows"].pop(9), lambda s: s["rows"][9].update(value=None),
                lambda s: s["rows"].append(copy.deepcopy(s["rows"][0])), lambda s: s.update(metric_basis="rolling_month_average")):
            doc, _, _ = fixture()
            mutate(doc["weekly_business_contract"]["daily_vehicle"]["source"])
            with self.assertRaises(ValueError):
                validate_business_contract(doc["weekly_business_contract"])

    def test_stale_scope_period_keep_and_omitted_slots_rejected(self):
        mutations = [lambda c: c.update(cutoff="2026-10-16"), lambda c: c.update(period_key="2026-10-W3"),
            lambda c: c["daily_vehicle"]["source"].update(owner="another"),
            lambda c: c["slots"][0].update(action="keep"), lambda c: c["slots"].pop()]
        for mutate in mutations:
            doc, _, _ = fixture()
            mutate(doc["weekly_business_contract"])
            with self.assertRaises(ValueError):
                validate_business_contract(doc["weekly_business_contract"])

    def test_actual_task_and_readback_are_required(self):
        doc, intent, observation = fixture()
        validate_business_manifest(doc, tasks=[intent], observations={"daily": observation})
        with self.assertRaises(ValueError):
            validate_business_manifest(doc, tasks=[])
        with self.assertRaises(ValueError):
            validate_business_manifest(doc, observations={})
        observation["observed_values"][0][4] = "99"
        with self.assertRaises(ValueError):
            validate_business_manifest(doc, observations={"daily": observation})

    def test_protected_target_cannot_be_in_dynamic_write_range(self):
        doc, _, _ = fixture()
        doc["weekly_business_contract"]["slots"][0]["target_range"] = "A4:G4"
        with self.assertRaisesRegex(ValueError, "protected monthly target"):
            validate_business_contract(doc["weekly_business_contract"])

    def test_amendment_does_not_require_unrelated_independent_source_but_full_week_does(self):
        doc, _, _ = fixture()
        c = doc["weekly_business_contract"]
        validate_business_contract(c)
        c["mode"] = "full_week"
        with self.assertRaisesRegex(ValueError, "cannot skip"):
            validate_business_contract(c)
        profile = {"template": {"daily_vehicle_policy": "required_source_backed", "independent_paid_policy": "required_source_backed",
            "source_backed_policy_scope": {"owner": c["owner"], "report_url": c["report_url"]}}}
        identity = {"owner": c["owner"], "report_url": c["report_url"], "period": c["period"], "target_cutoff": c["cutoff"]}
        with self.assertRaisesRegex(ValueError, "profile requires"):
            enforce_profile_refresh(profile, mode="full_week", identity=identity, contracts=[])
        enforce_profile_refresh(profile, mode="amendment", identity=identity, contracts=[])

    def test_independent_inventory_every_dynamic_slot_required_targets_excluded(self):
        doc, _, _ = fixture()
        contract = doc["weekly_business_contract"]
        contract["mode"] = "full_week"
        contract["required_fields"].append("independent_paid")
        contract["independent_paid"] = {"kind":"aeolus_independent_paid", "owner":"test-owner", "window_start":"2026-10-01", "window_end":"2026-10-23",
            "url":"https://example.invalid/paid", "panel":"独立付费管理", "metric":"独立付费实际", "evidence_ref":"fixture://independent-source",
            "date_evidence": synthetic_date_evidence("test-owner"),
            "field_inventory":[{"field_id":"target", "kind":"target", "value":None, "evidence_ref":"fixture://blank-target"},
                {"field_id":"actual", "kind":"dynamic", "metric":"actual", "value":123, "evidence_ref":"fixture://actual"},
                {"field_id":"count", "kind":"dynamic", "metric":"merchant_count", "value":4, "evidence_ref":"fixture://count"}]}
        with self.assertRaisesRegex(ValueError, "required refreshed slots"):
            validate_business_contract(contract)
        for metric in ("actual", "merchant_count"):
            contract["slots"].append(dict(contract["slots"][0], slot_id="paid_"+metric, metric="independent_paid."+metric))
        values = validate_business_contract(contract)
        self.assertNotIn("independent_paid.target", values)
        contract["independent_paid"]["field_inventory"][1]["value"] = None
        with self.assertRaisesRegex(ValueError, "missing is not zero"):
            validate_business_contract(contract)

    def test_final_ledger_profile_blocks_old_missing_contract(self):
        from validate_live_run_ledger import good_fixture, validate
        ledger = good_fixture()
        url = ledger["paste_transactions"][0]["target_url"]
        profile = {"subject":{"owner":"o"}, "documents":{"weekly_report":{"url":url}},
            "template":{"daily_vehicle_policy":"required_source_backed","independent_paid_policy":"required_source_backed",
                "source_backed_policy_scope":{"owner":"o","report_url":url}}}
        self.assertTrue(any("profile requires fresh" in error for error in validate(ledger,profile=profile)))
        ledger["mode"] = "amendment"
        self.assertFalse(any("profile requires fresh" in error for error in validate(ledger,profile=profile)))

    def test_qa_extra_task_cannot_write_month_target_even_with_anchor_alias(self):
        for anchor in ("daily", "renamed-anchor"):
            doc, daily, _ = fixture()
            doc["tables"]["target_override"] = {"values_tsv":"999\n"}
            extra = dict(daily,task_key="target_override",target_range="A4",payload_pointer="/tables/target_override",
                scope=dict(daily["scope"],anchor=anchor))
            with tempfile.TemporaryDirectory() as tmp:
                source = Path(tmp)/"source.json"
                source.write_text(json.dumps(doc))
                tasks = []
                for intent in (daily,extra):
                    intent.update(source_file=str(source),expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
                    tasks.append({"task_key":intent["task_key"],"intent":intent,"stage":"author","route_key":"ui/values"})
                with self.assertRaisesRegex(BatchError,"protected monthly target"):
                    _validate_task_list({"run_id":"qa", "required_task_keys":["daily","target_override"],"tasks":tasks},Path(tmp)/"plan.json")
                pre = dict(extra,phase="preflight",observed_scope=extra["scope"],blocked_recipes=[],clipboard_text="999\n")
                self.assertTrue(any("protected monthly target" in e for e in check(pre)))

    def test_qa_target_protection_covers_other_manifest_but_distinct_observed_table_is_allowed(self):
        doc, daily, _ = fixture()
        doc["weekly_business_contract"]["protected_targets"][0]["table_id"] = "native-daily"
        with tempfile.TemporaryDirectory() as tmp:
            source, other = Path(tmp)/"source.json", Path(tmp)/"other.json"
            source.write_text(json.dumps(doc))
            other.write_text(json.dumps({"tables":{"x":{"values_tsv":"999\n"}}}))
            daily.update(source_file=str(source),expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            extra = dict(daily,task_key="other",source_file=str(other),expected_source_sha256=hashlib.sha256(other.read_bytes()).hexdigest(),
                target_range="A4",payload_pointer="/tables/x")
            tasks = [{"task_key":"daily","intent":daily},{"task_key":"other","intent":extra}]
            with self.assertRaisesRegex(BatchError,"protected monthly target"):
                _validate_canonical_consumers(tasks)
            extra.update(target_table_id="native-other",table_identity_ref="fixture://observed-other-table")
            _validate_canonical_consumers(tasks)
            # Direct checks of the contract-bound task require actual table
            # identity observations, not just a claimed distinct frozen ID.
            doc["tables"]["x"] = {"values_tsv":"999\n"}
            source.write_text(json.dumps(doc))
            extra.update(source_file=str(source),expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            pre = dict(extra,phase="preflight",observed_scope=extra["scope"],blocked_recipes=[],clipboard_text="999\n")
            self.assertTrue(any("observed native table ID" in e for e in check(pre)))
            pre.update(observed_target_table_id="native-other",observed_table_identity_ref="fixture://actual-target-table")
            self.assertEqual(check(pre),[])

    def test_qa_scale_zero_and_arbitrary_scale_rejected_percent_only_for_ratio(self):
        for value in (0,-1,2,100):
            doc,_,_ = fixture()
            doc["weekly_business_contract"]["slots"][0]["binding"]["scale"] = value
            with self.assertRaisesRegex(ValueError,"display scale"):
                validate_business_manifest(doc)
        doc,_,_ = fixture()
        for slot in doc["weekly_business_contract"]["slots"]:
            slot["binding"]["scale"] = 0
        doc["tables"]["daily"]["values_tsv"] = "0\t0\t0\t0\t0\t0\n"
        with self.assertRaisesRegex(ValueError,"display scale"):
            validate_business_manifest(doc)
        doc,_,_ = fixture()
        doc["weekly_business_contract"]["slots"][1]["binding"]["scale"] = 100
        doc["tables"]["daily"]["values_tsv"] = "100\t50\t100\t100\t0\t100\n"
        validate_business_manifest(doc)

    def test_qa_core_promotion_cannot_relabel_itself_as_independent_paid(self):
        for panel,metric in (("核心指标","总推广收入"),("核心指标","独立付费收入"),("独立付费管理","总推广收入"),("独立付费管理","C2独立付费收入")):
            doc,_,_ = fixture()
            c = doc["weekly_business_contract"]
            c.update(mode="full_week",required_fields=["daily_vehicle","independent_paid"])
            c["independent_paid"]={"kind":"aeolus_independent_paid","owner":"test-owner","window_start":"2026-10-01","window_end":"2026-10-23",
                "url":"https://example.invalid/core","panel":panel,"metric":metric,"evidence_ref":"fixture://core",
                "field_inventory":[{"field_id":"actual","kind":"dynamic","metric":"actual","value":100,"evidence_ref":"fixture://actual"}]}
            c["slots"].append(dict(c["slots"][0],slot_id="independent",metric="independent_paid.actual"))
            with self.assertRaisesRegex(ValueError,"independent paid source"):
                validate_business_manifest(doc)

    def test_qa_previous_cutoff_bound_to_actual_full_week_identity(self):
        doc,_,_ = fixture()
        c=doc["weekly_business_contract"]
        c.update(mode="full_week",previous_cutoff="2026-10-09",policies={"daily_vehicle":"required_source_backed"})
        profile={"template":{"daily_vehicle_policy":"required_source_backed", "source_backed_policy_scope":{"owner":c["owner"],"report_url":c["report_url"]}}}
        identity={"owner":c["owner"],"report_url":c["report_url"],"target_period":c["period"],"target_cutoff":c["cutoff"],"source_cutoff":"2026-10-16"}
        with self.assertRaisesRegex(ValueError,"scope/period/mode"):
            enforce_profile_refresh(profile,mode="full_week",identity=identity,contracts=[c])

    def test_write_intent_and_batch_initialization_and_final_gate(self):
        doc, intent, observed = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "source.json"
            source.write_text(json.dumps(doc))
            intent.update(source_file=str(source), expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            task = {"task_key": "daily", "stage": "author", "route_key": "browser/daily", "intent": intent}
            _validate_task_list({"run_id": "test-run", "required_task_keys": ["daily"], "tasks": [task]}, Path(tmp) / "plan.json")
            preflight = dict(intent, phase="preflight", observed_scope=intent["scope"], blocked_recipes=[], clipboard_text=doc["tables"]["daily"]["values_tsv"])
            self.assertEqual(check(preflight), [])
            with self.assertRaisesRegex(BatchError, "readback"):
                _validate_canonical_consumers([task], final=True)
            task["postcheck_observation"] = observed
            _validate_canonical_consumers([task], final=True)
            post = dict(intent, phase="postcheck", blocked_recipes=[], **{k:v for k,v in observed.items() if k != "task_key"})
            self.assertEqual(check(post), [])
            post["observed_values"][0][4] = "99"
            self.assertTrue(any("source-derived" in e for e in check(post)))
            doc["weekly_business_contract"]["slots"].pop()
            source.write_text(json.dumps(doc))
            intent["expected_source_sha256"] = hashlib.sha256(source.read_bytes()).hexdigest()
            with self.assertRaisesRegex(BatchError, "required refreshed slots"):
                _validate_task_list({"run_id": "test-run", "required_task_keys": ["daily"], "tasks": [task]}, Path(tmp) / "plan.json")


class PlanAndTagTests(unittest.TestCase):
    def test_final_ids_override_and_totals_never_restore_user_deletion(self):
        candidates = [{"owner": "o", "cutoff": "2026-10-23", "source_ref": "fixture://plan", "merchant_id": str(i), "action": action, "quantity": qty}
            for i, action, qty in [(1,"new_sign",20),(2,"recovery",153),(3,"recovery",29),(4,"existing_stock_growth",31)]]
        exclusions = [{"owner":"o", "cutoff":"2026-10-23", "merchant_id":"3", "authorization_ref":"fixture://user-delete"}]
        plan = build_action_plan(owner="o", cutoff="2026-10-23", candidates=candidates, exclusions=exclusions)
        self.assertEqual(plan["totals"]["total"], 204)
        self.assertNotIn("3", [r["merchant_id"] for r in plan["entries"]])
        validate_action_plan(plan)
        plan["totals"]["total"] = 233
        with self.assertRaises(ValueError):
            validate_action_plan(plan)
        candidates.append(copy.deepcopy(candidates[0]))
        with self.assertRaises(ValueError):
            build_action_plan(owner="o", cutoff="2026-10-23", candidates=candidates, exclusions=exclusions)

    def archive(self):
        return {"schema": "merchant-tag-archive.v1", "records": [{"owner":"o", "merchant_id":"001", "list_type":"dropped", "source_period":"7-10月",
            "captured_at":"2026-10-26T12:00:00+08:00", "source":{"url":"https://example.invalid/sheet", "sheet_id":"s", "range":"A2:F2", "evidence_ref":"fixture://native"},
            "fields":{"reason":{"value":"人工标签", "cell_type":"native_dropdown", "cell_ref":"E2", "css":{"color":"red"}},
                      "recovery":{"value":"否", "cell_type":"native_dropdown", "cell_ref":"F2"},
                      "other":{"value":"", "cell_type":"unknown", "cell_ref":"G2"}}}]}

    def test_archive_blank_no_values_metadata_and_unknown_preserved(self):
        archive = self.archive()
        before = copy.deepcopy(archive)
        validate_tag_archive(archive)
        self.assertEqual(archive, before)
        self.assertEqual(archive["records"][0]["fields"]["recovery"]["value"], "否")
        with self.assertRaisesRegex(ValueError, "unknown"):
            inherit_native_tags(archive, owner="o",merchant_id="001",list_type="dropped",before="2026-10-27T00:00:00+08:00",target_fields={})

    def test_latest_blank_inherits_by_id_and_listtype_never_default(self):
        archive = self.archive()
        archive["records"][0]["fields"].pop("other")
        later = copy.deepcopy(archive["records"][0])
        later["captured_at"] = "2026-10-26T13:00:00+08:00"
        later["fields"]["reason"]["value"] = ""
        archive["records"].append(later)
        target = {"reason":{"cell_type":"native_dropdown","options":["人工标签"]}, "recovery":{"cell_type":"native_dropdown","options":["是","否"]}}
        args = dict(owner="o",merchant_id="001",list_type="dropped",before="2026-10-27T00:00:00+08:00",target_fields=target)
        result = inherit_native_tags(archive, **args)
        self.assertEqual(result["fields"]["reason"]["value"], "")
        self.assertEqual(result["fields"]["recovery"]["value"], "否")
        self.assertEqual(inherit_native_tags(archive, **dict(args,list_type="inventory_decline"))["status"], "NO_ARCHIVED_LABEL")
        self.assertEqual(inherit_native_tags(archive, **dict(args,merchant_id="002"))["status"], "NO_ARCHIVED_LABEL")

    def test_archive_is_checked_in_real_batch_path_and_tsv_cannot_send_native_tags(self):
        archive = self.archive()
        archive["records"][0]["fields"].pop("other")
        binding = dict(owner="o",merchant_id="001",list_type="dropped",before="2026-10-27T00:00:00+08:00",
            target_fields={"reason":{"cell_type":"native_dropdown","options":["人工标签"]}, "recovery":{"cell_type":"native_dropdown","options":["是","否"]}})
        binding["resolved"] = inherit_native_tags(archive, **binding)
        binding["task_key"] = "daily"
        doc, intent, _ = fixture()
        doc.update(merchant_tag_archive=archive, native_dropdown_bindings=[binding])
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp)/"tags.json"
            source.write_text(json.dumps(doc))
            intent.update(source_file=str(source),expected_source_sha256=hashlib.sha256(source.read_bytes()).hexdigest())
            task = {"task_key":"daily", "intent":intent}
            _validate_canonical_consumers([task])
            pre = dict(intent,phase="preflight",observed_scope=intent["scope"],blocked_recipes=[],clipboard_text=doc["tables"]["daily"]["values_tsv"])
            self.assertTrue(any("plain TSV" in e for e in check(pre)))
            binding["resolved"]["fields"]["recovery"]["value"] = "是"
            source.write_text(json.dumps(doc))
            with self.assertRaisesRegex(BatchError, "latest archived"):
                _validate_canonical_consumers([task])


if __name__ == "__main__":
    unittest.main()
