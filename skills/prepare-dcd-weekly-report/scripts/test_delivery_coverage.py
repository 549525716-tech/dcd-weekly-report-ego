"""Self-contained coverage checks; synthetic receipts are not live acceptance."""
import copy
import json
import unittest

from weekly_delivery_coverage import SCHEMA, inventory, profile_inventory, validate_coverage, validate_lifecycle_coverage
from plan_weekly_run import plan, POLICY
from validate_live_run_ledger import validate, good_fixture


class DeliveryCoverageTests(unittest.TestCase):
    def setUp(self):
        self.required = inventory(["report", "attainment_plan", "drop_review"], ["daily_vehicle", "independent_paid"])
        self.packet = {"schema": SCHEMA, "run_id": "r", "scope_revision": "v", "items": []}
        for item in self.required:
            self.packet["items"].append(dict(key=item["key"], status="PASS", scope_revision="v",
                artifact_revision=1, evidence_ref="fixture:actual-read", sha256="a"*64,
                save_ref="fixture:save", reload_ref="fixture:reload", saved_at="2026-10-30T18:00:00+08:00",
                reloaded_at="2026-10-30T18:00:01+08:00", readback_at="2026-10-30T18:00:02+08:00"))

    def check(self, packet=None):
        return validate_coverage(self.packet if packet is None else packet, self.required, run_id="r", scope_revision="v")

    def test_complete_includes_nonqueue_delivery(self):
        self.assertEqual(self.check(), [])
        keys = {item["key"] for item in self.required}
        self.assertIn("report.native_dropdowns", keys)
        self.assertIn("report.independent_merchant_details", keys)
        self.assertIn("drop_review.merchant_tag_archive", keys)
        self.assertIn("marketing_plan.values", keys)

    def test_each_missing_item_blocks_even_when_queue_done(self):
        for item in self.required:
            packet = copy.deepcopy(self.packet)
            packet["write_queue_done"] = 122
            packet["items"] = [x for x in packet["items"] if x["key"] != item["key"]]
            self.assertTrue(any(item["key"] in e for e in self.check(packet)))

    def test_unknown_duplicate_stale_mixed_and_read_before_save_block(self):
        for mutation in (lambda p: p["items"].append(p["items"][0]),
                         lambda p: p.update(scope_revision="old"),
                         lambda p: p["items"][0].update(status="DONE"),
                         lambda p: p["items"][0].update(evidence_ref=""),
                         lambda p: p["items"][0].update(readback_at="2026-10-30T17:00:00+08:00"),
                         lambda p: p["items"][0].update(artifact_revision="another"),
                         lambda p: p["items"].append(dict(key="unauthorized.values"))):
            packet = copy.deepcopy(self.packet)
            mutation(packet)
            self.assertTrue(self.check(packet))

    def test_archive_requires_hash(self):
        next(x for x in self.packet["items"] if x["key"].endswith("merchant_tag_archive"))["sha256"] = "bad"
        self.assertTrue(any("SHA256" in e for e in self.check()))

    def test_scope_no_support_by_profile_alone_and_query_does_not_hide_doc(self):
        profile = {"documents": {"weekly_report": {"url": "https://example.test/wiki/r"},
            "attainment_plan": {"url": "https://example.test/wiki/s?sheet=old"}}}
        required = profile_inventory(profile, ["https://example.test/wiki/r"])
        self.assertTrue(all(x["artifact"] == "report" for x in required))
        required = profile_inventory(profile, ["https://example.test/wiki/s?sheet=new"])
        self.assertEqual({x["artifact"] for x in required}, {"vehicle_plan", "marketing_plan"})

    def test_final_validator_actual_entrypoint_rejects_missing_coverage(self):
        ledger = good_fixture()
        url = ledger["scope_review"]["authorized_destinations"][0]
        profile = {"template": {"id": "weekly-2026-10-v2"}, "documents": {"weekly_report": {"url": url}}}
        self.assertTrue(any("delivery coverage is missing" in e for e in validate(ledger, profile=profile)))
        required = profile_inventory(profile, [url])
        packet = copy.deepcopy(self.packet)
        packet.update(run_id=ledger["run_id"], scope_revision=ledger["scope_revision"])
        packet["items"] = [x for x in packet["items"] if x["key"] in {r["key"] for r in required}]
        for item in packet["items"]:
            item["scope_revision"] = ledger["scope_revision"]
        ledger["delivery_coverage"] = packet
        self.assertEqual(validate(ledger, profile=profile), [])

    def test_live_profile_cannot_be_omitted_and_mode_cannot_be_renamed(self):
        ledger = good_fixture()
        self.assertTrue(any("resolved profile" in e for e in validate(ledger, require_profile=True)))
        for profile in ({}, {"template": {}}, {"template": {"id": "nonsense"}}):
            self.assertTrue(any("profile" in e for e in validate(ledger, profile=profile, require_profile=True)))
        ledger["mode"] = "arbitrary"
        self.assertTrue(any("unknown live" in e for e in validate(ledger)))

    def test_current_lifecycle_events_must_match_every_delivery_key(self):
        from validate_browser_session_ledger import Ledger
        url = "https://example.test/wiki/report"
        profile = {"documents": {"weekly_report": {"url": url}}}
        required = inventory(["report"])
        packet = copy.deepcopy(self.packet)
        packet["items"] = [x for x in packet["items"] if x["key"] in {r["key"] for r in required}]
        packet["artifact_bindings"] = {"report": {"document_url": url, "artifact": "week", "revision": 1,
            "save_event_id": "s", "reload_event_id": "l"}}
        for item in packet["items"]:
            item["readback_event_id"] = "r"
        session = {"state": "VERIFIED", "events": [
            {"event_id": "b", "kind": "bind", "tab_id": "t", "browser_id": "c", "document_url": url,
                "origin": "user_existing", "role": "report"},
            {"event_id": "m", "kind": "mutate", "tab_id": "t", "artifact": "week", "revision": 1},
            {"event_id": "s", "kind": "commit", "tab_id": "t", "artifact": "week", "revision": 1,
                "saved_signal": "saved", "evidence_ref": "fixture:save"},
            {"event_id": "l", "kind": "reload", "tab_id": "t", "artifact": "week", "revision": 1,
                "reason": "final_verify", "method": "browser_api", "tool_ref": "fixture:reload"},
            {"event_id": "r", "kind": "read", "tab_id": "t", "artifact": "week", "revision": 1,
                "purpose": "post_reload_readback", "tool_ref": "fixture:actual-read", "delivery_keys": [x["key"] for x in required]},
            {"event_id": "v", "kind": "verified"}]}
        browser = Ledger()
        browser.process(session)
        self.assertEqual(validate_lifecycle_coverage(packet, required, profile, session, browser), [])
        for mutation in (lambda p: p["artifact_bindings"]["report"].update(revision=2),
                         lambda p: p["items"][0].update(readback_event_id="s"),
                         lambda p: p["items"][0].update(evidence_ref="old"),
                         lambda p: p["artifact_bindings"]["report"].update(document_url=url+"-other")):
            changed = copy.deepcopy(packet)
            mutation(changed)
            self.assertTrue(validate_lifecycle_coverage(changed, required, profile, session, browser))
        for keys in ([], ",".join(x["key"] for x in required), {x["key"]: False for x in required}):
            session["events"][4]["delivery_keys"] = keys
            self.assertTrue(validate_lifecycle_coverage(packet, required, profile, session, browser))

    def test_planner_emits_full_inventory_before_writes(self):
        request = {"mode": "full_week", "has_verified_period": False, "scope_resolved": True,
            "template_id": "weekly-2026-10-v2", "changed_artifacts": ["report", "attainment_plan", "drop_review"],
            "template_preflight": {"template_id": "weekly-2026-10-v2", "source_layout_matches": True,
                "observation_ref": "fixture:template", "location_archive_ref": "fixture:locations"},
            "continuation": {"identity": {"owner": "synthetic", "report_url": "https://example.test/wiki/r", "period": "2026-10-W5"},
                "workflow_authorized": True, "authorization_ref": "fixture:user", "issues": []}}
        result = plan(request, json.loads(POLICY.read_text()))
        self.assertEqual(result["status"], "READY")
        self.assertIn("drop_review.native_dropdowns", {x["key"] for x in result["delivery_inventory"]})
        self.assertEqual(result["batch_api"]["readbacks"], "executor.readBatch")


if __name__ == "__main__":
    unittest.main()
