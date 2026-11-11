"""Offline evidence migration and counterexamples. Never opens or writes a browser.

Uses the preserved real October replay files read-only, with copied queue/runtime
state and a synthetic fresh-session envelope around archived DOM snapshots.
PASS is not a claim of live resume, ownership, persistence or control release.
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
import time
import unittest
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

import run_weekly_batch as batch
from weekly_execution_runtime import Runtime, RuntimeError_


FIXTURE = Path(os.environ.get("WEEKLY_REPLAY_FIXTURE", str(Path(__file__).parent / "private-replay-not-bundled")))


class _ActualProse(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.active = False
        self.bold = False
        self.text = ""
        self.runs = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "span":
            self.active = attrs.get("data-string") == "true" and attrs.get("data-enter") != "true"
            self.bold = "font-weight:bold" in attrs.get("style", "").replace(" ", "")

    def handle_endtag(self, tag):
        if tag == "span":
            self.active = False

    def handle_data(self, text):
        if self.active:
            start = len(self.text)
            self.text += text
            if self.runs and self.runs[-1]["bold"] == self.bold:
                self.runs[-1]["end"] = len(self.text)
            else:
                self.runs.append({"start": start, "end": len(self.text), "bold": self.bold})


@unittest.skipUnless((FIXTURE / "execution-state.json").exists(), "archived replay fixture not installed")
class ResumeBindingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="weekly-binding-test-")
        self.root = Path(self.temp.name)
        self.original_path = FIXTURE / "execution-state.json"
        self.original_hash = batch._sha256(self.original_path)
        self.state = self.root / "execution-state.json"
        shutil.copy2(self.original_path, self.state)
        shutil.copy2(FIXTURE / "execution-state.json.runtime.json", Path(str(self.state) + ".runtime.json"))
        self.original = json.loads(self.state.read_text())
        identity = self.original["run_identity"]
        self.now = time.time()
        self.binding = {"actor_id": "fixture-controller", "session_id": "fixture-new-session",
                        "tab_id": "fixture-new-tab", "document_url": identity["report_url"]}
        self.target = json.loads((FIXTURE / "final-reloaded-w3-dom.json").read_text())
        source = json.loads((FIXTURE / "source-w2-complete-dom.json").read_text())
        # DOM-only simulated reload numbers; stable record IDs and source content
        # remain the actual archived values. Never present this as fresh live UI.
        for block in source:
            block["id"] = str(int(block["id"]) + 10000)
            block["html"] = re.sub(r'(data-(?:block|zone)-id=")(\d+)(")',
                                   lambda m: m[1] + str(int(m[2]) + 10000) + m[3], block["html"])
        self.snapshot = {"schema": "weekly-browser-snapshot.v1", **self.binding, "owner": identity["owner"],
                         "observed_at": datetime.fromtimestamp(self.now, timezone.utc).isoformat(),
                         "evidence_ref": "fixture://archived-DOM-synthetic-session",
                         "complete_document": True, "blocks": self.target + source}
        self.snapshot_path = self.root / "fresh-snapshot.json"
        self.save_snapshot()
        self.continuation = self.root / "continuation.json"
        self.write(self.continuation, {"identity": {"owner": identity["owner"], "report_url": identity["report_url"],
                                                   "period": identity["target_period"]},
                                      "workflow_authorized": True, "authorization_ref": "fixture://isolated-only", "issues": []})
        self.r = Runtime(self.state, self.continuation, clock=lambda: self.now)

    def tearDown(self):
        self.assertEqual(batch._sha256(self.original_path), self.original_hash, "real run changed")
        self.temp.cleanup()

    def write(self, path, value):
        path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")

    def descriptor(self, path):
        return {"path": str(path), "sha256": batch._sha256(path)}

    def save_snapshot(self):
        self.write(self.snapshot_path, self.snapshot)

    def review(self):
        state, rt = self.r.load()
        return {"schema": "weekly-binding-rebase.v1", "expected_state_sha256": batch._sha256(self.state),
                "previous_transition_sha256": (rt.get("binding") or {}).get("transition_sha256"),
                "decision_ref": "fixture://independent-review", "audit_ref": "fixture://settled-audit",
                "baseline_provenance_ref": "fixture://original-saved-copy-and-W2-before-crash",
                "baseline_target": self.descriptor(FIXTURE / "copied-w3-dom.json"),
                "baseline_source": self.descriptor(FIXTURE / "source-w2-complete-dom.json"),
                "fresh_snapshot": self.descriptor(self.snapshot_path), "from_binding": rt.get("binding"),
                "to_binding": {k: self.snapshot[k] for k in self.binding},
                "settlement": {"write_call_settled": True, "write_outcome_audited": True,
                               "additional_write_performed": False, "old_controller_quiesced": True,
                               "ownership_conflict": False, "evidence_ref": "fixture://settled-old-calls"}}

    def post(self, view):
        current = view["current"]
        block = next(x for x in self.target if x["record"] == current["runtime_locator"]["record_id"])
        parsed = _ActualProse(); parsed.feed(block["html"])
        return {"task_key": current["task_key"], "observed_scope": current["runtime_intent"]["scope"],
                "observed_text": parsed.text, "observed_inline_style_runs": parsed.runs,
                "observed_result_ref": "fixture://actual-archived-paragraph-readback",
                "observed_binding": view["runtime"]["binding"], "binding_result_ref": "fixture://new-session",
                "observed_locator": current["runtime_locator"], "locator_result_ref": "fixture://actual-record-root"}

    def close_old_failure(self):
        view = self.r.inspect()
        post = self.post(view)
        post.update(reobservation_of_failure_evidence=view["current"]["failure_evidence"],
                    write_call_settled=True, write_outcome_audited=True,
                    reobservation_audit_ref="fixture://settled-old-failure", additional_write_performed=False)
        return self.r.record(post)

    def pre(self, view):
        post = self.post(view)
        text = post.pop("observed_text"); post.pop("observed_inline_style_runs"); post.pop("observed_result_ref")
        offsets = view["current"]["intent"]["expected_selection_offsets"]
        return dict(post, current_text=text, selected_span_start=offsets["start"], selected_span_end=offsets["end"],
                    selected_span_text=text[offsets["start"]:offsets["end"]])

    def test_real_fixture_rebind_close_failed_then_dispatch_only_remaining(self):
        result = self.r.rebind(self.review())
        self.assertEqual(result["status"], "REBIND_REVIEWED_NO_WRITE")
        self.assertEqual(result["current_status"], "failed")
        self.assertNotIn("copy_week", result["remaining_task_keys"])
        state = json.loads(self.state.read_text())
        for old, new in zip(self.original["tasks"], state["tasks"]):
            self.assertEqual(old, {k: v for k, v in new.items() if k not in {"runtime_locator", "runtime_binding"}})
        view = self.r.inspect()
        self.assertEqual(view["current"]["runtime_intent"]["expected_zone_id"], "24")
        self.assertIn("zone=1992", view["current"]["intent"]["scope"]["anchor"])
        self.assertIn("zone=24", view["current"]["runtime_intent"]["scope"]["anchor"])
        old_ticket = view["runtime"]["ticket"]
        with self.assertRaises(RuntimeError_): self.r.claim(old_ticket, view["runtime"]["binding"])
        self.assertEqual(self.r.audit(old_ticket, "fixture://new-session-settled-readonly-audit", True)["status"],
                         "AUDITED_NOT_RETRY_AUTHORIZED")
        self.assertEqual(json.loads(self.r.path.read_text())["tickets"][old_ticket]["status"], "REVOKED")
        with self.assertRaises(RuntimeError_): self.r.claim(old_ticket, view["runtime"]["binding"])
        self.assertEqual(self.close_old_failure()["status"], "DONE")
        view = self.r.inspect()
        self.assertEqual(view["current"]["task_key"], "prose_commercial_variance")
        token = self.r.begin(self.pre(view))["ticket"]
        sent = self.r.claim(token, view["runtime"]["binding"])
        self.assertEqual(sent["action"]["payload"], view["current"]["intent"]["replacement_text"])
        self.assertEqual(self.r.record(self.post(view))["status"], "DONE")
        self.assertEqual(self.r.inspect()["current"]["task_key"], "prose_commercial_analysis")
        closed = json.loads(self.state.read_text())["tasks"][11]
        self.assertEqual(closed["attempts"], 1)
        self.assertEqual(closed["failure_history"], self.original["tasks"][11]["failure_history"])

    def test_missing_or_duplicate_target_never_redirects_to_source(self):
        for blocks in (self.snapshot["blocks"][len(self.target):], self.snapshot["blocks"] + [self.target[0]]):
            with self.subTest(count=len(blocks)):
                self.snapshot["blocks"] = blocks; self.save_snapshot()
                with self.assertRaises(batch.BatchError): self.r.rebind(self.review())
        self.assertNotIn("binding_chain", json.loads(self.state.read_text()))

    def test_changed_source_owner_document_and_record_fail_closed(self):
        original = copy.deepcopy(self.snapshot)
        for field, value in (("owner", "other-owner"), ("document_url", "https://example.invalid/other")):
            self.snapshot = dict(original, **{field: value}); self.save_snapshot()
            with self.subTest(field=field), self.assertRaises(batch.BatchError): self.r.rebind(self.review())
        self.snapshot = copy.deepcopy(original)
        self.snapshot["blocks"][-1]["text"] += "changed user text"; self.save_snapshot()
        with self.assertRaises(batch.BatchError): self.r.rebind(self.review())
        self.snapshot = copy.deepcopy(original)
        self.snapshot["blocks"][0]["record"] = "differentW3"
        self.snapshot["blocks"][0]["html"] = self.snapshot["blocks"][0]["html"].replace("ZXgEdnKhcoGAhpxn1DqcM9Ayn8g", "differentW3")
        self.save_snapshot()
        with self.assertRaises(batch.BatchError): self.r.rebind(self.review())

    def test_new_observation_cannot_become_original_baseline(self):
        review = self.review()
        review["baseline_target"] = self.descriptor(FIXTURE / "final-reloaded-w3-dom.json")
        with self.assertRaises(batch.BatchError): self.r.rebind(review)

    def test_stale_review_stale_snapshot_and_false_settlement_rejected(self):
        review = self.review(); review["expected_state_sha256"] = "0" * 64
        with self.assertRaises(RuntimeError_): self.r.rebind(review)
        review = self.review(); review["settlement"]["write_call_settled"] = False
        with self.assertRaises(batch.BatchError): self.r.rebind(review)
        self.now += 121
        with self.assertRaises(RuntimeError_): self.r.rebind(self.review())

    def test_unsettled_ticket_blocks_migration(self):
        rt = json.loads(self.r.path.read_text())
        next(t for t in rt["tickets"].values() if t["task_key"] == "prose_commercial_progress")["settled"] = False
        self.write(self.r.path, rt)
        with self.assertRaises(RuntimeError_): self.r.rebind(self.review())

    def test_old_scope_or_epoch_observation_and_claim_rejected(self):
        self.r.rebind(self.review()); self.close_old_failure()
        view = self.r.inspect(); pre = self.pre(view)
        bad = dict(pre, observed_scope=view["current"]["intent"]["scope"])
        with self.assertRaises(RuntimeError_): self.r.begin(bad)
        stale = dict(view["runtime"]["binding"], session_id="old-session")
        with self.assertRaises(RuntimeError_): self.r.begin(dict(pre, observed_binding=stale))
        ticket = self.r.begin(pre)["ticket"]
        with self.assertRaises(RuntimeError_): self.r.claim(ticket)
        with self.assertRaises(RuntimeError_): self.r.claim(ticket, stale)
        self.assertEqual(self.r.claim(ticket, view["runtime"]["binding"])["status"], "DISPATCH_ONCE")

    def test_second_epoch_revokes_prepared_ticket_and_preserves_pending(self):
        self.r.rebind(self.review()); self.close_old_failure()
        view = self.r.inspect(); ticket = self.r.begin(self.pre(view))["ticket"]
        with self.assertRaises(RuntimeError_): self.r.rebind(self.review())
        self.r.audit(ticket, "fixture://prepared-call-settled-no-send-audit", True)
        self.snapshot["session_id"] = "fixture-second-session"
        self.snapshot_path = self.root / "fresh-snapshot-epoch2.json"
        self.save_snapshot()
        result = self.r.rebind(self.review())
        self.assertEqual(result["binding"]["epoch"], 2)
        self.assertEqual(result["current_status"], "pending")
        with self.assertRaises(RuntimeError_): self.r.claim(ticket, view["runtime"]["binding"])
        self.assertEqual(self.r.inspect()["status"], "AUDIT_PENDING")

    def test_tampered_locator_or_chain_rejected_on_every_load(self):
        self.r.rebind(self.review())
        state = json.loads(self.state.read_text()); good = copy.deepcopy(state)
        state["tasks"][11]["runtime_locator"]["record_id"] = "other-person"
        self.write(self.state, state)
        with self.assertRaises(batch.BatchError): self.r.inspect()
        good["binding_chain"][0]["review"]["decision_ref"] = "tampered-review"
        self.write(self.state, good)
        with self.assertRaises(batch.BatchError): self.r.inspect()

    def test_done_replay_attempt_reset_and_history_erasure_rejected(self):
        self.r.rebind(self.review())
        original = json.loads(self.state.read_text())
        for index, field, value in ((0, "status", "outstanding"), (11, "attempts", 0), (11, "failure_history", [])):
            state = copy.deepcopy(original); state["tasks"][index][field] = value
            self.write(self.state, state)
            with self.subTest(field=field), self.assertRaises(batch.BatchError): self.r.inspect()


if __name__ == "__main__":
    unittest.main()
