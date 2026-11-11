"""Self-contained synthetic native-copy recovery; no archived run or browser.

The simulated document is independent of the frozen expectations. Only claim's
returned payload mutates it. Checkpoint snapshots are observations of that model.
This is local dispatch/recovery proof, not saved live-report acceptance.
"""
import copy
import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import run_weekly_batch as batch
from weekly_execution_runtime import Runtime, RuntimeError_
from weekly_native_resume import _selected, _text


SECTIONS = ["一、车源进度", "二、商业化进度", "三、独立付费专项", "四、优秀商家案例"]


class NativeResumeFixture:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.now = 1800000000.0
        self.identity = {"owner": "测试负责人", "report_url": "https://example.invalid/synthetic-weekly",
                         "source_period": "10月W4", "target_period": "10月W5",
                         "source_cutoff": "2026-10-23", "target_cutoff": "2026-10-30"}
        self.source = self.native("s", 200, self.identity["source_period"])
        self.target = self.native("t", 100, self.identity["target_period"])
        self.source_path = self.save("source-native.json", self.wrapped(self.source))
        self.target_path = self.save("target-native.json", self.wrapped(self.target))
        self.copy_path = self.save("copy-result.json", {"url": self.identity["report_url"], "blocks": [
            {"record_id": rid, "block_id": str(bid), "type": self.target["recordMap"][rid]["snapshot"]["type"]}
            for rid, bid in zip(self.target["recordIds"], self.target["blockIds"])]})
        self.live = {rid: {"text": _text(row), "styles": [{"start": 0, "end": len(_text(row)), "bold": False}]}
                     for data in (self.source, self.target) for rid, row in _selected(data, batch.BatchError).items()}
        self.original_live = copy.deepcopy(self.live)
        self.sends = []
        self.manifest = {"source_hashes": {str(self.target_path): batch._sha256(self.target_path)}, "cells": {}}
        tasks = [{"task_key": "copy", "stage": "copy", "route_key": "fixture/native-copy",
                  "intent": {"task_key": "copy", "recipe_id": "weekly_native_copy_v1",
                             "scope": self.scope("before-source"), "source_file": str(self.source_path),
                             "expected_source_sha256": batch._sha256(self.source_path),
                             "expected_toc_prefix": ["10月W5", "10月W4", "10月W3"],
                             "expected_target_heading_count": 1, "expected_source_unchanged": True,
                             "expected_section_counts": dict.fromkeys(SECTIONS, 1)}}]
        self.manifest_path = self.root / "manifest.json"
        for index in range(4):
            key = "cell_" + str(index)
            cell = {"table_record": "t-table", "cell_record": "t-cell-" + str(index),
                    "cell_textblock_record": "t-text-" + str(index), "zone_id": str(102 + index * 2),
                    "row_index": 0, "column_index": index, "source_ref": "fixture://native-cell"}
            payload = {"native_table_cell": cell, "expected_old_text": "10", "expected_selected_span": "10",
                       "replacement_text": str(20 + index), "final_body": str(20 + index),
                       "expected_span_start": 0, "expected_span_end": 2,
                       "expected_before_inline_style_runs": [{"start": 0, "end": 2, "bold": False}],
                       "expected_inline_style_runs": [{"start": 0, "end": 2, "bold": False}]}
            self.manifest["cells"][key] = payload
            intent = {k: copy.deepcopy(v) for k, v in payload.items() if k != "final_body"}
            intent.update(task_key=key, recipe_id="prose_inline_v1", scope=self.scope("block:" + str(101 + index * 2)),
                          source_file=str(self.manifest_path), payload_pointer="/cells/" + key,
                          expected_text=payload["final_body"], expected_zone_id=cell["zone_id"],
                          ui_target_context={"block_id": str(101 + index * 2), "record_id": cell["cell_textblock_record"], "zone_id": cell["zone_id"]})
            tasks.append({"task_key": key, "stage": "author", "route_key": "fixture/native-cell", "intent": intent})
        self.save("manifest.json", self.manifest)
        for task in tasks[1:]:
            task["intent"]["expected_source_sha256"] = batch._sha256(self.manifest_path)
        self.plan_path = self.save("plan.json", {"schema": "weekly-batch.v1", "run_id": "self-contained-native-resume",
            "run_identity": self.identity, "required_task_keys": [t["task_key"] for t in tasks], "tasks": tasks})
        self.continuation = self.save("continuation.json", {"identity": {"owner": self.identity["owner"],
            "report_url": self.identity["report_url"], "period": self.identity["target_period"]},
            "workflow_authorized": True, "authorization_ref": "fixture://synthetic-test-only", "issues": []})
        self.state = self.root / "state.json"
        self.r = Runtime(self.state, self.continuation, clock=lambda: self.now)
        self.r.runner("init", plan=str(self.plan_path))
        self.sealed_hashes = {p: batch._sha256(p) for p in (self.plan_path, self.manifest_path, self.source_path, self.target_path, self.copy_path)}

    def scope(self, anchor):
        return {"url": self.identity["report_url"], "week": self.identity["target_period"], "anchor": anchor}

    @staticmethod
    def native(prefix, offset, heading):
        records = {}
        def add(suffix, kind, text="", parent="document", **extra):
            rid = prefix + "-" + suffix
            snapshot = {"type": kind, "parent_id": parent, **extra}
            if kind not in ("table", "table_cell"):
                snapshot["text"] = {"initialAttributedTexts": {"text": {"0": text}}}
            records[rid] = {"id": rid, "snapshot": snapshot}
            return rid
        roots = [add("heading", "heading1", heading)]
        roots += [add("section-" + str(i), "heading2", text) for i, text in enumerate(SECTIONS)]
        table = add("table", "table", rows_id=["row"], columns_id=["c" + str(i) for i in range(4)],
                    cell_set={"rowc" + str(i): {"block_id": prefix + "-cell-" + str(i), "merge_info": {"row_span": 1, "col_span": 1}} for i in range(4)})
        roots.append(table)
        for i in range(4):
            cell = add("cell-" + str(i), "table_cell", parent=table, children=[prefix + "-text-" + str(i)])
            add("text-" + str(i), "text", "10", parent=cell)
        roots.append(add("prose", "text", "本周：旧"))
        roots.append(add("protected", "text", "只读月目标100；第四节保留"))
        return {"recordIds": roots, "blockIds": list(range(offset + 20, offset + 20 + len(roots))), "recordMap": records}

    @staticmethod
    def wrapped(data):
        return [{"entries": [{"mimeType": "docx/record", "text": json.dumps(data, ensure_ascii=False)}]}]

    def save(self, name, value):
        path = self.root / name
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
        return path

    def desc(self, path):
        return {"path": str(path), "sha256": batch._sha256(path)}

    def copied(self):
        common = {"task_key": "copy", "observed_scope": self.scope("before-source")}
        self.r.runner("begin", observation={**common, "rich_feishu_record": True,
            "source_heading_start": "10月W4", "right_boundary_exclusion": True,
            "observed_toc_prefix": ["10月W4", "10月W3"], "target_heading_count": 0})
        return self.r.runner("record", observation={**common, "observed_result_ref": str(self.copy_path),
            "observed_result": {"ref": str(self.copy_path), "rich_feishu_record": True, "source_heading_start": "10月W4",
                "right_boundary_exclusion": True, "content_blocks": [{"record": r, "id": str(b), "type": self.target["recordMap"][r]["snapshot"]["type"]}
                    for r, b in zip(self.target["recordIds"], self.target["blockIds"])]},
            "observed_toc_prefix": ["10月W5", "10月W4", "10月W3"], "target_heading_count": 1,
            "source_unchanged": True, "section_counts": dict.fromkeys(SECTIONS, 1)})

    def observation(self, view, after=False):
        task = view["current"]
        intent = task["runtime_intent"]
        cell = intent["native_table_cell"]
        actual = self.live[cell["cell_textblock_record"]]
        obs = {"task_key": task["task_key"], "observed_scope": intent["scope"],
               "observed_native_table_cell": {**{k: v for k, v in cell.items() if k != "source_ref"}, "cell_count": 1, "textblock_count": 1},
               "native_table_cell_result_ref": "fixture://actual-model-cell"}
        if "runtime_locator" in task:
            obs.update(observed_binding=task["runtime_binding"], binding_result_ref="fixture://current-model-session",
                       observed_locator=task["runtime_locator"], locator_result_ref="fixture://current-model-record")
        if after:
            obs.update(observed_text=actual["text"], observed_inline_style_runs=actual["styles"], observed_result_ref="fixture://model-readback/" + task["task_key"])
            if task.get("failure_evidence"):
                obs.update(reobservation_of_failure_evidence=task["failure_evidence"], write_call_settled=True,
                           write_outcome_audited=True, reobservation_audit_ref="fixture://audited-model", additional_write_performed=False)
        else:
            endpoint = {k: cell[k] for k in ("table_record", "cell_record", "cell_textblock_record", "zone_id")}
            obs.update(current_text=actual["text"], selected_span_text=actual["text"], selected_span_start=0,
                       selected_span_end=len(actual["text"]), observed_before_inline_style_runs=actual["styles"],
                       observed_cell_selection={"range_count": 1, "collapsed": False, "anchor": dict(endpoint, offset=0), "focus": dict(endpoint, offset=len(actual["text"]))},
                       cell_selection_result_ref="fixture://model-selection")
        return copy.deepcopy(obs)

    def dispatch(self, ambiguous=False):
        view = self.r.inspect()
        ticket = self.r.begin(self.observation(view))["ticket"]
        action = self.r.claim(ticket, view["current"].get("runtime_binding"))
        task = action["current"]
        rid = task["runtime_intent"]["native_table_cell"]["cell_textblock_record"]
        self.live[rid]["text"] = action["action"]["payload"]
        self.live[rid]["styles"] = [{"start": 0, "end": len(action["action"]["payload"]), "bold": False}]
        self.sends.append(task["task_key"])
        if ambiguous:
            self.r.incident("timeout after model mutation", "fixture://ambiguous-send")
            self.r.runner("fail", evidence="fixture://ambiguous-send", reason="actual effect needs audit")
        else:
            self.r.record(self.observation(view, after=True))
        return ticket

    def review(self, *, segmented=True):
        state, rt = self.r.load()
        epoch = len(state.get("binding_chain", [])) + 1
        binding = {"actor_id": "synthetic-controller", "session_id": "session-" + str(epoch),
                   "tab_id": "tab-" + str(epoch), "document_url": self.identity["report_url"]}
        records = []
        for data in (self.target, self.source):
            for rid, row in _selected(data, batch.BatchError).items():
                snap = row["snapshot"]
                bid = str(10000 * epoch + len(records))
                records.append({"record_id": rid, "block_id": bid, "zone_id": bid if "text" in snap else None,
                                "type": snap["type"], "parent_record_id": snap["parent_id"], "text": self.live[rid]["text"]})
        fresh_source = copy.deepcopy(self.source)
        by_id = {r["record_id"]: r for r in records}
        fresh_source["blockIds"] = [int(by_id[r]["block_id"]) for r in fresh_source["recordIds"]]
        native_path = self.save("fresh-source-" + str(epoch) + ".json", self.wrapped(fresh_source))
        stamp = datetime.fromtimestamp(self.now, timezone.utc).isoformat()
        snapshot = {"schema": "weekly-browser-native-snapshot.v1", **binding, "owner": self.identity["owner"],
            "observed_at": stamp, "evidence_ref": "fixture://synthetic-snapshot", "complete_document": True,
            "roots": self.target["recordIds"] + self.source["recordIds"], "records": records, "source_native": self.desc(native_path)}
        if segmented:
            current = self.r.current(state)
            cell = current["intent"]["native_table_cell"] if current else None
            ids = ([cell[k] for k in ("table_record", "cell_record", "cell_textblock_record")]
                   if cell else [self.target["recordIds"][0], self.source["recordIds"][0]])
            fields = ("record_id", "block_id", "zone_id", "type", "parent_record_id")
            old = datetime.fromtimestamp(self.now - 600, timezone.utc).isoformat()
            snapshot["capture_batches"] = [{"observed_at": when, "evidence_ref": "fixture://capture/" + str(i), "record_ids": selected,
                "identities": [{k: by_id[r][k] for k in fields} for r in selected]} for i, (when, selected) in enumerate(((old, list(by_id)), (stamp, ids)))]
            snapshot["identity_checkpoint"] = {"observed_at": stamp, "evidence_ref": "fixture://final-current-checkpoint", "record_ids": ids}
        snapshot_path = self.save("snapshot-" + str(epoch) + ".json", snapshot)
        return {"schema": "weekly-binding-rebase.native-copy.v1", "expected_state_sha256": batch._sha256(self.state),
            "previous_transition_sha256": (rt.get("binding") or {}).get("transition_sha256"), "from_binding": rt.get("binding"), "to_binding": binding,
            "decision_ref": "fixture://bounded-review", "audit_ref": "fixture://settled-audit", "baseline_provenance_ref": "fixture://frozen-original-copy",
            "baseline_target": self.desc(self.copy_path), "baseline_source": self.desc(self.source_path), "baseline_target_native": self.desc(self.target_path),
            "fresh_snapshot": self.desc(snapshot_path), "settlement": {"write_call_settled": True, "write_outcome_audited": True,
                "additional_write_performed": False, "old_controller_quiesced": True, "ownership_conflict": False, "evidence_ref": "fixture://settlement"}}

    def invariants(self):
        for path, sha in self.sealed_hashes.items():
            assert batch._sha256(path) == sha, path
        for rid, original in self.original_live.items():
            if rid.startswith("s-") or rid == "t-protected":
                assert self.live[rid] == original, rid


class NativeResumeIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="weekly-native-integration-")
        self.f = NativeResumeFixture(self.temp.name)

    def tearDown(self):
        self.f.invariants()
        self.temp.cleanup()

    def recover(self):
        f = self.f
        f.copied()
        f.dispatch()
        ticket = f.dispatch(ambiguous=True)
        f.r = Runtime(f.state, f.continuation, clock=lambda: f.now)
        with self.assertRaisesRegex(RuntimeError_, "unsettled"):
            f.r.rebind(f.review())
        self.assertEqual(f.r.begin({})["status"], "BLOCKED")
        f.r.audit(ticket, "fixture://original-call-settled", True)
        f.r.rebind(f.review())
        with self.assertRaises(RuntimeError_):
            f.r.claim(ticket, f.r.inspect()["runtime"]["binding"])
        f.r.record(f.observation(f.r.inspect(), after=True))
        return ticket

    def finish(self):
        f = self.f
        while f.r.inspect()["status"] == "NEXT_TASK":
            f.dispatch()
        self.assertEqual(f.r.inspect()["status"], "READY_FOR_FINAL_QA")
        self.assertEqual(f.r.runner("next")["status"], "READY_FOR_FINAL_QA")
        state = batch._load_state(f.state)
        self.assertTrue(all(t["status"] == "done" and t["attempts"] == 1 for t in state["tasks"]))
        self.assertEqual(f.sends, ["cell_0", "cell_1", "cell_2", "cell_3"])
        self.assertEqual(len(state["tasks"][2]["failure_history"]), 1)
        self.assertTrue(state["not_verified"])

    def test_copy_timeout_rebind_next_task_to_done_without_replay(self):
        self.recover()
        self.assertEqual(self.f.r.inspect()["current"]["task_key"], "cell_2")
        self.finish()

    def test_second_rebind_preserves_prior_epoch_done_receipts(self):
        self.recover()
        self.f.dispatch()
        prior = copy.deepcopy(batch._load_state(self.f.state)["tasks"][2:4])
        self.f.r.rebind(self.f.review())
        self.finish()
        self.assertEqual(batch._load_state(self.f.state)["tasks"][2:4], prior)

    def test_source_history_and_missing_current_checkpoint_rejected(self):
        f = self.f
        f.copied()
        review = f.review()
        path = Path(review["fresh_snapshot"]["path"])
        original = json.loads(path.read_text())
        for mutation in (lambda s: s["identity_checkpoint"].update(record_ids=["t-table"]),
                         lambda s: next(r for r in s["records"] if r["record_id"] == "s-text-0").update(text="changed history")):
            snapshot = copy.deepcopy(original)
            mutation(snapshot)
            f.save(path.name, snapshot)
            review["fresh_snapshot"] = f.desc(path)
            with self.assertRaises(batch.BatchError):
                f.r.rebind(review)
        self.assertNotIn("binding_chain", batch._load_state(f.state))

    def test_rebind_queue_commit_survives_companion_save_interruption(self):
        f = self.f
        f.copied()
        ticket = f.dispatch(ambiguous=True)
        f.r.audit(ticket, "fixture://settled-before-rebind", True)
        review = f.review()
        with patch.object(f.r, "save", side_effect=OSError("synthetic crash after queue commit")):
            with self.assertRaisesRegex(OSError, "after queue commit"):
                f.r.rebind(review)
        f.r = Runtime(f.state, f.continuation, clock=lambda: f.now)
        view = f.r.inspect()
        self.assertEqual(view["runtime"]["binding"]["epoch"], 1)
        self.assertEqual(view["status"], "BLOCKED")
        with self.assertRaises(RuntimeError_):
            f.r.claim(ticket, view["runtime"]["binding"])
        f.r.record(f.observation(view, after=True))
        while f.r.inspect()["status"] == "NEXT_TASK":
            f.dispatch()
        self.assertEqual(f.r.runner("next")["status"], "READY_FOR_FINAL_QA")
        self.assertEqual(f.sends, ["cell_0", "cell_1", "cell_2", "cell_3"])

    def test_rebind_does_not_erase_done_failure_history_or_admit_old_zone(self):
        self.recover()
        f = self.f
        view = f.r.inspect()
        original = batch._load_state(f.state)
        for index, key, value in ((0, "status", "outstanding"), (2, "attempts", 0), (2, "failure_history", [])):
            tampered = copy.deepcopy(original)
            tampered["tasks"][index][key] = value
            f.save(f.state.name, tampered)
            with self.subTest(key=key), self.assertRaises(batch.BatchError):
                f.r.inspect()
        f.save(f.state.name, original)
        stale = f.observation(view)
        stale["observed_native_table_cell"]["zone_id"] = view["current"]["intent"]["native_table_cell"]["zone_id"]
        with self.assertRaises((RuntimeError_, batch.BatchError)):
            f.r.begin(stale)
        self.assertEqual(f.r.inspect()["current"]["queue_status"], "outstanding")
        self.finish()

    def test_runtime_and_runner_share_final_canonical_gate(self):
        self.recover()
        self.finish()
        state = batch._load_state(self.f.state)
        # Corrupt only stored observation, not the frozen plan/intent. This
        # previously passed runtime.inspect while runner next rejected it.
        state["tasks"][3]["postcheck_observation"]["observed_binding"]["session_id"] = "stale-session"
        self.f.save(self.f.state.name, state)
        with self.assertRaises(batch.BatchError):
            self.f.r.inspect()
        with self.assertRaises(batch.BatchError):
            self.f.r.runner("next")

    def test_all_done_rebind_is_read_only_and_requires_fresh_both_boundaries(self):
        self.recover()
        self.finish()
        f = self.f
        tasks = copy.deepcopy(batch._load_state(f.state)["tasks"])
        review = f.review()
        path = Path(review["fresh_snapshot"]["path"])
        snapshot = json.loads(path.read_text())
        missing = copy.deepcopy(snapshot)
        missing["identity_checkpoint"]["record_ids"] = ["t-heading"]
        f.save(path.name, missing)
        review["fresh_snapshot"] = f.desc(path)
        with self.assertRaises(batch.BatchError):
            f.r.rebind(review)
        f.save(path.name, snapshot)
        review["fresh_snapshot"] = f.desc(path)
        result = f.r.rebind(review)
        self.assertIsNone(result["current_status"])
        self.assertEqual(result["remaining_task_keys"], [])
        self.assertEqual(batch._load_state(f.state)["tasks"], tasks)
        self.assertEqual(f.r.inspect()["runtime"]["binding"]["epoch"], 2)
        self.assertEqual(f.r.begin({})["status"], "READY_FOR_FINAL_QA")
        self.assertEqual(f.sends, ["cell_0", "cell_1", "cell_2", "cell_3"])

    def test_record_queue_commit_survives_companion_save_interruption(self):
        f = self.f
        f.copied()
        ticket = f.dispatch(ambiguous=True)
        f.r.audit(ticket, "fixture://settled-before-rebind", True)
        f.r.rebind(f.review())
        observation = f.observation(f.r.inspect(), after=True)
        with patch.object(f.r, "save", side_effect=OSError("synthetic crash after DONE commit")):
            with self.assertRaisesRegex(OSError, "after DONE commit"):
                f.r.record(observation)
        self.assertEqual(batch._load_state(f.state)["tasks"][1]["status"], "done")
        f.r = Runtime(f.state, f.continuation, clock=lambda: f.now)
        self.assertEqual(f.r.inspect()["current"]["task_key"], "cell_1")
        rt = json.loads(f.r.path.read_text())
        self.assertEqual(rt["tickets"][ticket]["status"], "DONE")
        self.assertEqual(rt["events"][-1]["kind"], "local_effect_reconciled")
        with self.assertRaises(RuntimeError_):
            f.r.claim(ticket, f.r.inspect()["runtime"]["binding"])
        f.r.rebind(f.review())
        while f.r.inspect()["status"] == "NEXT_TASK":
            f.dispatch()
        self.assertEqual(f.r.runner("next")["status"], "READY_FOR_FINAL_QA")
        self.assertEqual(f.sends, ["cell_0", "cell_1", "cell_2", "cell_3"])

    def test_companion_reconciliation_rejects_damaged_receipt_and_unproven_attempt(self):
        f = self.f
        f.copied()
        ticket = f.dispatch(ambiguous=True)
        f.r.audit(ticket, "fixture://settled-before-rebind", True)
        f.r.rebind(f.review())
        observation = f.observation(f.r.inspect(), after=True)
        with patch.object(f.r, "save", side_effect=OSError("synthetic companion failure")):
            with self.assertRaises(OSError):
                f.r.record(observation)
        state = batch._load_state(f.state)
        rt = json.loads(f.r.path.read_text())
        damaged = copy.deepcopy(state)
        damaged["tasks"][1]["postcheck_observation"]["observed_text"] = "wrong"
        f.save(f.state.name, damaged)
        with self.assertRaises((RuntimeError_, batch.BatchError)):
            f.r.inspect()
        f.save(f.state.name, state)
        for field, value in (("preflight_digest", "wrong"), ("action_digest", "wrong"), ("status", "PREPARED"), ("settled", False)):
            damaged_rt = copy.deepcopy(rt)
            damaged_rt["tickets"][ticket][field] = value
            f.save(f.r.path.name, damaged_rt)
            with self.subTest(field=field), self.assertRaises(RuntimeError_):
                f.r.inspect()
            self.assertNotEqual(json.loads(f.r.path.read_text())["tickets"][ticket]["status"], "DONE")
        self.assertEqual(f.sends, ["cell_0"])


if __name__ == "__main__":
    unittest.main()
