import unittest
from copy import deepcopy
from validate_browser_session_ledger import Ledger, LedgerError, canonical

URL = "https://tenant.feishu.cn/wiki/report?sheet=tkXzIH#x"
BASE = {"tab_id":"t1", "browser_id":"b1", "document_url":URL, "origin":"user_existing", "role":"report"}

def ev(i, kind, **kw): return dict(event_id=i, kind=kind, **kw)

def replacement(i="replacement", **overrides):
    fields = dict(tab_id="t2", browser_id="b1", document_url=URL,
        origin="run_created", role="report", controller="executor",
        inventory_checked=True, reason="current_tab_unusable", no_reusable_tab=False,
        recovery=dict(original_tab_id="t1", authorization_ref="user://authorize-replacement",
            failure_evidence="tool://original-control-unavailable", safe_state_ref="audit://saved-state",
            old_controller_quiesced=True, pending_writes_audited=True, ownership_conflict=False))
    fields.update(overrides)
    return ev(i, "create", **fields)

class LedgerTests(unittest.TestCase):
    def run_events(self, events, state="in_progress"):
        return Ledger(state).process({"state":state, "events":events})

    def test_reuse_two_sheets_and_handoff(self):
        out = self.run_events([ev("b", "bind", **BASE), ev("m", "mutate", tab_id="t1", artifact="marketing", revision=1), ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1"), ev("v", "mutate", tab_id="t1", artifact="vehicle", revision=1), ev("c2", "commit", tab_id="t1", transaction_status="completed", transaction_audit_ref="audit://transaction/2"), ev("l", "lease_transfer", tab_id="t1", controller="qa"), ev("rm", "reload", tab_id="t1", artifact="marketing", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/marketing")])
        self.assertTrue(out["ok"]); self.assertEqual(out["tabs"]["t1"]["leases"], ["executor", "qa"])

    def test_canonical_document_state_shared_by_qa_tab(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("q", "bind", tab_id="q", browser_id="b2", document_url=URL+"&sheet=zcO0Fi", origin="qa_fallback", role="qa"))
        l.handle(ev("m", "mutate", tab_id="t1", artifact="marketing", revision=1)); l.handle(ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1"))
        self.assertTrue(l.handle(ev("r", "reload", tab_id="q", artifact="marketing", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/1"))["ok"])

    def test_missing_page_only_one_create_and_duplicate_block(self):
        e = [ev("c1", "create", tab_id="t1", browser_id="b", document_url=URL, origin="run_created", role="source", inventory_checked=True, no_reusable_tab=True), ev("c2", "create", tab_id="t2", browser_id="b", document_url=URL, origin="run_created", role="source", inventory_checked=True, no_reusable_tab=True)]
        with self.assertRaisesRegex(LedgerError, "c2"): self.run_events(e)

    def test_hash_sheet_dedupe_and_same_tab_rebind(self):
        l=Ledger(); l.handle(ev("a", "bind", **BASE)); self.assertTrue(l.handle(ev("b", "bind", **dict(BASE, document_url=URL+"&x=1")))["ok"])
        with self.assertRaisesRegex(LedgerError, "c"): l.handle(ev("c", "bind", **dict(BASE, document_url="https://other.example/wiki/report")))

    def test_closed_tab_cannot_rebind_and_identity_is_immutable(self):
        l=Ledger("VERIFIED"); l.handle(ev("b", "bind", **BASE));
        with self.assertRaisesRegex(LedgerError, "x"): l.handle(ev("x", "bind", **dict(BASE, origin="run_created")))
        q=dict(tab_id="q", browser_id="b", document_url=URL, origin="link_probe", role="probe")
        l.handle(ev("q", "bind", **q)); l.handle(ev("qc", "close", tab_id="q", reason="cleanup", verified=True))
        with self.assertRaisesRegex(LedgerError, "qr"): l.handle(ev("qr", "bind", **q))

    def test_qa_fallback_only_one_and_unknown(self):
        l=Ledger(); kw=dict(browser_id="b", document_url=URL, origin="qa_fallback", role="qa", inventory_checked=True, no_reusable_tab=True, session_isolation_evidence="isolated")
        l.handle(ev("a", "create", tab_id="q1", **kw))
        with self.assertRaisesRegex(LedgerError, "q2"): l.handle(ev("q2", "create", tab_id="q2", **kw))
        with self.assertRaisesRegex(LedgerError, "u"): l.handle(ev("u", "mutate", tab_id="missing", artifact="x", revision=1))

    def test_pending_blocks_transfer_and_reload(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("m", "mutate", tab_id="t1", artifact="x", revision=1, pending_writes=True))
        with self.assertRaisesRegex(LedgerError, "l"): l.handle(ev("l", "lease_transfer", tab_id="t1", controller="qa"))
        with self.assertRaisesRegex(LedgerError, "r"): l.handle(ev("r", "reload", tab_id="t1", artifact="x", revision=1, reason="after_repair", method="browser_api", tool_ref="tool://reload/blocked"))

    def test_duplicate_reload_and_repair_dirty_reload(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("m", "mutate", tab_id="t1", artifact="x", revision=1)); l.handle(ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1")); l.handle(ev("r1", "reload", tab_id="t1", artifact="x", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/1"))
        with self.assertRaisesRegex(LedgerError, "r2"): l.handle(ev("r2", "reload", tab_id="t1", artifact="x", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/2"))
        l.handle(ev("m2", "mutate", tab_id="t1", artifact="x", revision=2)); l.handle(ev("c2", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/2")); l.handle(ev("r3", "reload", tab_id="t1", artifact="x", revision=2, reason="after_repair", method="browser_toolbar", tool_ref="tool://reload/3"))

    def test_close_boundaries_cleanup_and_origin(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE))
        with self.assertRaisesRegex(LedgerError, "x"): l.handle(ev("x", "close", tab_id="t1", reason="cleanup"))
        q=dict(browser_id="b", document_url=URL, origin="link_probe", role="probe")
        l.handle(ev("q", "bind", tab_id="q", **q))
        l.state="VERIFIED"; self.assertTrue(l.handle(ev("q2", "close", tab_id="q", reason="cleanup", verified=True))["ok"])

    def test_invalid_reason_prefix_and_cross_origin(self):
        l=Ledger(); l.handle(ev("bind-1", "bind", **BASE))
        with self.assertRaisesRegex(LedgerError, "r"): l.handle(ev("r", "reload", tab_id="t1", artifact="x", revision=1, reason="field_done"))
        with self.assertRaisesRegex(LedgerError, "p"): l.handle(ev("p", "future", tab_id="t1"))

    def test_state_create_and_close_boundaries(self):
        with self.assertRaises(ValueError): Ledger().process({"state":"BROKEN", "events":[]})
        l=Ledger(); bad=dict(browser_id="b", document_url=URL, origin="qa_fallback", role="qa", inventory_checked=True, no_reusable_tab=True)
        with self.assertRaisesRegex(LedgerError, "q"): l.handle(ev("q", "create", tab_id="q", **bad))
        bad2=dict(browser_id="b", document_url=URL, origin="user_existing", role="source", inventory_checked=True, no_reusable_tab=True)
        with self.assertRaisesRegex(LedgerError, "u"): l.handle(ev("u", "create", tab_id="u", **bad2))
        p=dict(tab_id="p", browser_id="b", document_url=URL, origin="run_created", role="probe")
        l.handle(ev("pb", "bind", **p))
        with self.assertRaisesRegex(LedgerError, "pr"): l.handle(ev("pr", "close", tab_id="p", reason="field_done"))
        with self.assertRaisesRegex(LedgerError, "pc"): l.handle(ev("pc", "close", tab_id="p", reason="cleanup"))
        l.state="VERIFIED"; l.handle(ev("ok", "verified")); self.assertTrue(l.handle(ev("pc2", "close", tab_id="p", reason="cleanup"))["ok"])

    def test_verified_requires_clean_and_all_artifacts_reloaded(self):
        with self.assertRaisesRegex(LedgerError, "m"): self.run_events([ev("b", "bind", **BASE), ev("m", "mutate", tab_id="t1", artifact="x", revision=1)], state="VERIFIED")
        out=self.run_events([ev("b", "bind", **BASE), ev("m", "mutate", tab_id="t1", artifact="x", revision=1), ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1"), ev("r", "reload", tab_id="t1", artifact="x", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/1"), ev("read", "read", tab_id="t1", purpose="post_reload_readback", artifact="x", revision=1, tool_ref="tool://read/1"), ev("ok", "verified")], state="VERIFIED")
        self.assertTrue(out["ok"])

    def test_revision_monotonic_and_verified_invalidated_by_mutation(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("m", "mutate", tab_id="t1", artifact="x", revision=1)); l.handle(ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1")); l.handle(ev("r", "reload", tab_id="t1", artifact="x", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/1")); l.handle(ev("rb", "read", tab_id="t1", purpose="post_reload_readback", artifact="x", revision=1, tool_ref="tool://read/1"))
        with self.assertRaisesRegex(LedgerError, "m2"): l.handle(ev("m2", "mutate", tab_id="t1", artifact="x", revision=1))
        l.handle(ev("ok", "verified")); l.handle(ev("m3", "mutate", tab_id="t1", artifact="x", revision=2)); l.handle(ev("c3", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/2"))
        with self.assertRaisesRegex(LedgerError, "fin"): l.process({"state":"VERIFIED", "events":[ev("fin", "read", tab_id="t1")]})

    def test_pending_blocks_cross_tab_qa_reload_and_qa_cannot_mutate(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("q", "bind", tab_id="q", browser_id="b2", document_url=URL+"?sheet=x", origin="qa_fallback", role="qa"));
        l.handle(ev("m", "mutate", tab_id="t1", artifact="x", revision=1, pending_writes=True))
        with self.assertRaisesRegex(LedgerError, "r"): l.handle(ev("r", "reload", tab_id="q", artifact="x", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/blocked"))
        with self.assertRaisesRegex(LedgerError, "qm"): l.handle(ev("qm", "mutate", tab_id="q", artifact="q", revision=1))

    def test_pending_blocks_cross_tab_lease(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("q", "bind", tab_id="q", browser_id="b2", document_url=URL+"&sheet=x", origin="qa_fallback", role="qa")); l.handle(ev("m", "mutate", tab_id="t1", artifact="x", revision=1, pending_writes=True))
        with self.assertRaisesRegex(LedgerError, "l"): l.handle(ev("l", "lease_transfer", tab_id="q", controller="qa2"))

    def test_lost_requires_evidence_and_replacement_cannot_revive_old(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE))
        with self.assertRaisesRegex(LedgerError, "bad"): l.handle(ev("bad", "lost", tab_id="t1", inventory_checked=True))
        l.handle(ev("lost", "lost", tab_id="t1", inventory_checked=True, loss_evidence="tab disappeared"))
        with self.assertRaisesRegex(LedgerError, "old"): l.handle(ev("old", "read", tab_id="t1"))
        l.handle(ev("new", "create", tab_id="t2", browser_id="b", document_url=URL, origin="run_created", role="source", inventory_checked=True, no_reusable_tab=True))

    def test_recovery_stage_only_once(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("m", "mutate", tab_id="t1", artifact="x", revision=1)); l.handle(ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1"))
        l.handle(ev("r1", "reload", tab_id="t1", artifact="x", revision=1, reason="load_recovery", stage="load", failure_evidence="timeout", method="browser_api", tool_ref="tool://reload/1"))
        with self.assertRaisesRegex(LedgerError, "r2"): l.handle(ev("r2", "reload", tab_id="t1", artifact="x", revision=1, reason="load_recovery", stage="load", failure_evidence="timeout", method="browser_api", tool_ref="tool://reload/2"))

    def test_boot_recovery_zero_and_canonical_url_rules(self):
        l=Ledger(); l.handle(ev("b", "bind", **dict(BASE, document_url="https://tenant.feishu.cn/wiki/report?sheet=a#x")))
        l.handle(ev("boot", "reload", tab_id="t1", artifact="sheet", revision=0, reason="load_recovery", stage="boot", failure_evidence="not loaded", method="browser_api", tool_ref="tool://reload/boot"))
        with self.assertRaisesRegex(LedgerError, "again"): l.handle(ev("again", "reload", tab_id="t1", artifact="sheet", revision=0, reason="load_recovery", stage="boot", failure_evidence="not loaded", method="browser_api", tool_ref="tool://reload/again"))
        self.assertNotEqual(canonical("https://source.example/x?a=1"), canonical("https://source.example/x?a=2"))
        self.assertNotEqual(canonical("https://evilfeishu.cn/x"), canonical("https://evilfeishu.cn/x?x=1"))

    def test_verified_event_boundary_and_qa_fallback_retention(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("q0", "create", tab_id="q0", browser_id="b2", document_url=URL, origin="qa_fallback", role="qa", inventory_checked=True, no_reusable_tab=True, session_isolation_evidence="iso")); l.handle(ev("m", "mutate", tab_id="t1", artifact="x", revision=1)); l.handle(ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1")); l.handle(ev("r", "reload", tab_id="t1", artifact="x", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/1")); l.handle(ev("rb", "read", tab_id="q0", purpose="post_reload_readback", artifact="x", revision=1, tool_ref="tool://read/1")); l.handle(ev("v", "verified")); l.handle(ev("qc", "close", tab_id="q0", reason="cleanup"))
        with self.assertRaisesRegex(LedgerError, "q"): l.handle(ev("q", "create", tab_id="q", browser_id="b2", document_url=URL, origin="qa_fallback", role="qa", inventory_checked=True, no_reusable_tab=True, session_isolation_evidence="iso"))

    def test_qa_fallback_one_per_document(self):
        l=Ledger(); l.handle(ev("a", "create", tab_id="a", browser_id="b", document_url=URL, origin="qa_fallback", role="qa", inventory_checked=True, no_reusable_tab=True, session_isolation_evidence="iso"))
        l.handle(ev("b", "create", tab_id="b", browser_id="b", document_url="https://tenant.feishu.cn/wiki/other?sheet=x", origin="qa_fallback", role="qa", inventory_checked=True, no_reusable_tab=True, session_isolation_evidence="iso"))
        self.assertEqual(len(l.qa_fallback_docs), 2)

    def test_commit_without_save_or_completed_audit_evidence_is_rejected(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("m", "mutate", tab_id="t1", artifact="report", revision=1))
        with self.assertRaisesRegex(LedgerError, "c"):
            l.handle(ev("c", "commit", tab_id="t1"))

    def test_pending_false_does_not_bypass_commit_before_reload(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("m", "mutate", tab_id="t1", artifact="report", revision=1, pending_writes=False))
        with self.assertRaisesRegex(LedgerError, "r"):
            l.handle(ev("r", "reload", tab_id="t1", artifact="report", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/1"))

    def test_reload_rejects_keyboard_shortcut_and_missing_tool_ref(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("m", "mutate", tab_id="t1", artifact="report", revision=1))
        l.handle(ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1"))
        with self.assertRaisesRegex(LedgerError, "r1"):
            l.handle(ev("r1", "reload", tab_id="t1", artifact="report", revision=1, reason="final_verify", method="keyboard_shortcut", keys="super+r", tool_ref="tool://key/1"))
        with self.assertRaisesRegex(LedgerError, "r2"):
            l.handle(ev("r2", "reload", tab_id="t1", artifact="report", revision=1, reason="final_verify", method="browser_api"))

    def test_verified_requires_post_reload_readback_for_same_revision(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("m", "mutate", tab_id="t1", artifact="report", revision=1))
        l.handle(ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1"))
        l.handle(ev("r", "reload", tab_id="t1", artifact="report", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/1"))
        with self.assertRaisesRegex(LedgerError, "v"):
            l.handle(ev("v", "verified"))

    def test_generic_read_and_stale_revision_do_not_count_as_readback(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("m", "mutate", tab_id="t1", artifact="report", revision=1))
        l.handle(ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1"))
        l.handle(ev("r", "reload", tab_id="t1", artifact="report", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/1"))
        l.handle(ev("read", "read", tab_id="t1", tool_ref="tool://read/generic"))
        with self.assertRaisesRegex(LedgerError, "stale"):
            l.handle(ev("stale", "read", tab_id="t1", purpose="post_reload_readback", artifact="report", revision=0, tool_ref="tool://read/stale"))
        with self.assertRaisesRegex(LedgerError, "v"):
            l.handle(ev("v", "verified"))

    def test_repair_revision_requires_new_commit_reload_and_readback(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(ev("m1", "mutate", tab_id="t1", artifact="report", revision=1))
        l.handle(ev("c1", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1")); l.handle(ev("r1", "reload", tab_id="t1", artifact="report", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/1")); l.handle(ev("rb1", "read", tab_id="t1", purpose="post_reload_readback", artifact="report", revision=1, tool_ref="tool://read/1"))
        l.handle(ev("m2", "mutate", tab_id="t1", artifact="report", revision=2, pending_writes=False))
        with self.assertRaisesRegex(LedgerError, "r2"):
            l.handle(ev("r2", "reload", tab_id="t1", artifact="report", revision=2, reason="after_repair", method="browser_api", tool_ref="tool://reload/2"))
        with self.assertRaisesRegex(LedgerError, "v"):
            l.handle(ev("v", "verified"))
        l.handle(ev("c2", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/2"))
        l.handle(ev("r3", "reload", tab_id="t1", artifact="report", revision=2, reason="after_repair", method="browser_api", tool_ref="tool://reload/3"))
        with self.assertRaisesRegex(LedgerError, "v2"):
            l.handle(ev("v2", "verified"))
        l.handle(ev("rb2", "read", tab_id="t1", purpose="post_reload_readback", artifact="report", revision=2, tool_ref="tool://read/2"))
        self.assertTrue(l.handle(ev("v3", "verified"))["ok"])

    def test_one_reload_can_cover_multiple_range_readbacks(self):
        events=[ev("b", "bind", **BASE), ev("m", "mutate", tab_id="t1", artifact="report", revision=1),
            ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1"),
            ev("r", "reload", tab_id="t1", artifact="report", revision=1, reason="final_verify", method="browser_toolbar", tool_ref="tool://toolbar/reload/1"),
            ev("rb", "read", tab_id="t1", purpose="post_reload_readback", artifact="report", revision=1, tool_ref="tool://read/batch", ranges=["A1:C8", "H2:J9"]), ev("v", "verified")]
        self.assertTrue(self.run_events(events, state="VERIFIED")["ok"])

    def test_read_only_source_and_qa_are_not_forced_to_write(self):
        events=[ev("b", "bind", **dict(BASE, role="source")), ev("r", "read", tab_id="t1", tool_ref="tool://read/source"), ev("v", "verified")]
        self.assertTrue(self.run_events(events, state="VERIFIED")["ok"])
        l=Ledger(); l.handle(ev("b", "bind", **dict(BASE, role="source")))
        with self.assertRaisesRegex(LedgerError, "m"):
            l.handle(ev("m", "mutate", tab_id="t1", artifact="source", revision=1))

    def test_commit_must_target_one_of_multiple_independently_saved_artifacts(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE))
        l.handle(ev("m1", "mutate", tab_id="t1", artifact="marketing", revision=1, pending_writes=False))
        l.handle(ev("m2", "mutate", tab_id="t1", artifact="vehicle", revision=1, pending_writes=False))
        with self.assertRaisesRegex(LedgerError, "c0"):
            l.handle(ev("c0", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/ambiguous"))
        l.handle(ev("c1", "commit", tab_id="t1", artifact="marketing", revision=1, saved_signal="saved", evidence_ref="tool://save/marketing"))
        with self.assertRaisesRegex(LedgerError, "r1"):
            l.handle(ev("r1", "reload", tab_id="t1", artifact="marketing", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/marketing"))
        l.handle(ev("c2", "commit", tab_id="t1", artifact="vehicle", revision=1, saved_signal="saved", evidence_ref="tool://save/vehicle"))
        self.assertTrue(l.handle(ev("r2", "reload", tab_id="t1", artifact="marketing", revision=1, reason="final_verify", method="browser_api", tool_ref="tool://reload/marketing"))["ok"])

    def test_boot_recovery_cannot_bypass_another_unsaved_artifact(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE))
        l.handle(ev("m", "mutate", tab_id="t1", artifact="marketing", revision=1, pending_writes=False))
        with self.assertRaisesRegex(LedgerError, "boot"):
            l.handle(ev("boot", "reload", tab_id="t1", artifact="vehicle", revision=0, reason="load_recovery", stage="boot", failure_evidence="not loaded", method="browser_api", tool_ref="tool://reload/boot"))

    def test_controlled_replacement_preserves_original_and_document_state(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE))
        l.handle(ev("m", "mutate", tab_id="t1", artifact="report", revision=1))
        l.handle(ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1"))
        l.handle(ev("r", "reload", tab_id="t1", artifact="report", revision=1,
            reason="load_recovery", stage="load", failure_evidence="timeout",
            method="browser_api", tool_ref="tool://reload/1"))
        l.handle(ev("rb", "read", tab_id="t1", purpose="post_reload_readback",
            artifact="report", revision=1, tool_ref="tool://read/1"))
        l.handle(ev("v", "verified"))
        state_keys = ("dirty", "committed", "reloaded", "readbacks", "last_written", "recovery_stages", "verified_boundary")
        previous = deepcopy({key: getattr(l, key) for key in state_keys})
        out = l.handle(replacement(document_url="https://tenant.feishu.cn/wiki/report?sheet=other#part"))
        self.assertTrue(out["ok"])
        self.assertEqual(out["detail"]["recovery"]["authorization_ref"], "user://authorize-replacement")
        self.assertEqual(previous, {key: getattr(l, key) for key in state_keys})
        self.assertFalse(l.tabs["t1"]["closed"]); self.assertFalse(l.tabs["t1"]["lost"])
        self.assertEqual(l.tabs["t1"]["superseded_by"], "t2")
        self.assertEqual(l.tabs["t2"]["replaces_tab_id"], "t1")
        self.assertEqual(l.tabs["t2"]["leases"], ["executor"])
        self.assertTrue(l.handle(ev("history", "read", tab_id="t1"))["ok"])
        self.assertTrue(l.handle(ev("rebind", "bind", **BASE))["detail"]["reused"])
        with self.assertRaisesRegex(LedgerError, "superseded original tab cannot mutate"):
            l.handle(ev("old-write", "mutate", tab_id="t1", artifact="report", revision=2))
        with self.assertRaisesRegex(LedgerError, "must increase"):
            l.handle(ev("duplicate", "mutate", tab_id="t2", artifact="report", revision=1))
        with self.assertRaisesRegex(LedgerError, "already used"):
            l.handle(ev("duplicate-recovery", "reload", tab_id="t2", artifact="report", revision=1,
                reason="load_recovery", stage="load", failure_evidence="timeout",
                method="browser_api", tool_ref="tool://reload/again"))
        with self.assertRaisesRegex(LedgerError, "must not be closed"):
            l.handle(ev("close-original", "close", tab_id="t1", reason="cleanup"))
        self.assertTrue(l.handle(ev("new-write", "mutate", tab_id="t2", artifact="report", revision=2))["ok"])
        self.assertFalse(l.verified_boundary)
        l.handle(ev("new-save", "commit", tab_id="t2", saved_signal="saved", evidence_ref="tool://save/2"))
        l.handle(ev("new-reload", "reload", tab_id="t2", artifact="report", revision=2,
            reason="after_repair", method="browser_api", tool_ref="tool://reload/2"))
        l.handle(ev("new-readback", "read", tab_id="t2", purpose="post_reload_readback",
            artifact="report", revision=2, tool_ref="tool://read/2"))
        self.assertTrue(l.handle(ev("new-verified", "verified"))["ok"])

    def test_controlled_replacement_requires_explicit_evidence_and_strict_flags(self):
        refs = ("original_tab_id", "authorization_ref", "failure_evidence", "safe_state_ref")
        required = refs + ("old_controller_quiesced", "pending_writes_audited", "ownership_conflict")
        for field in required:
            for value in ("missing", None, "", " ", 0):
                with self.subTest(field=field, value=value):
                    l=Ledger(); l.handle(ev("b", "bind", **BASE)); event = replacement()
                    if value == "missing": event["recovery"].pop(field)
                    else: event["recovery"][field] = value
                    before = deepcopy(l.tabs)
                    with self.assertRaises(LedgerError): l.handle(event)
                    self.assertEqual(before, l.tabs); self.assertEqual(l.replacement_docs, {})
        for field, value in (("ownership_conflict", True), ("ownership_conflict", "false"),
                ("old_controller_quiesced", False), ("old_controller_quiesced", 1),
                ("pending_writes_audited", False), ("pending_writes_audited", 1)):
            with self.subTest(field=field, value=value):
                l=Ledger(); l.handle(ev("b", "bind", **BASE)); event = replacement()
                event["recovery"][field] = value
                with self.assertRaises(LedgerError): l.handle(event)

    def test_controlled_replacement_rejects_missing_recovery_inventory_and_fake_absence(self):
        cases = [{"recovery": None}, {"recovery": "evidence"}, {"reason": "load_recovery"},
            {"inventory_checked": False}, {"inventory_checked": 1}, {"no_reusable_tab": True},
            {"no_reusable_tab": "false"}]
        for changes in cases:
            with self.subTest(changes=changes):
                l=Ledger(); l.handle(ev("b", "bind", **BASE))
                with self.assertRaises(LedgerError): l.handle(replacement(**changes))
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); event = replacement(); event.pop("recovery")
        with self.assertRaisesRegex(LedgerError, "recovery evidence object"): l.handle(event)
        event = replacement("valid"); event.pop("no_reusable_tab")
        self.assertTrue(l.handle(event)["ok"])

    def test_controlled_replacement_requires_same_holder_and_write_role(self):
        cases = [{"controller": None}, {"controller": ""}, {"controller": "another-task"},
            {"origin": "user_existing"}, {"origin": "qa_fallback"}, {"origin": "link_probe"},
            {"role": "source"}, {"role": "qa"}, {"role": "probe"}, {"role": "planning"},
            {"tab_id": "t1"}, {"browser_id": ""}]
        for changes in cases:
            with self.subTest(changes=changes):
                l=Ledger(); l.handle(ev("b", "bind", **BASE))
                with self.assertRaises(LedgerError): l.handle(replacement(**changes))
        l=Ledger(); l.handle(ev("b", "bind", **dict(BASE, controller="owner")))
        l.handle(ev("handoff", "lease_transfer", tab_id="t1", controller="current-holder"))
        with self.assertRaisesRegex(LedgerError, "current holder"):
            l.handle(replacement(controller="owner"))
        self.assertTrue(l.handle(replacement("valid", controller="current-holder"))["ok"])

    def test_controlled_replacement_supports_planning_and_run_created_original(self):
        l=Ledger(); l.handle(ev("b", "create", **dict(BASE, origin="run_created", role="planning"),
            inventory_checked=True, no_reusable_tab=True))
        self.assertTrue(l.handle(replacement(role="planning"))["ok"])
        self.assertTrue(l.handle(ev("m", "mutate", tab_id="t2", artifact="planning", revision=1))["ok"])

    def test_controlled_replacement_requires_registered_live_same_document_original(self):
        l=Ledger()
        with self.assertRaisesRegex(LedgerError, "existing registered original"): l.handle(replacement())
        l=Ledger(); l.handle(ev("b", "bind", **BASE))
        with self.assertRaisesRegex(LedgerError, "canonical document"):
            l.handle(replacement(document_url="https://tenant.feishu.cn/wiki/different"))
        l.handle(ev("lost", "lost", tab_id="t1", inventory_checked=True, loss_evidence="tool://inventory-absent"))
        with self.assertRaisesRegex(LedgerError, "not a closed or lost tab"): l.handle(replacement("after-lost"))
        for origin, role in (("qa_fallback", "report"), ("user_existing", "source")):
            with self.subTest(origin=origin, role=role):
                l=Ledger(); l.handle(ev("b", "bind", **dict(BASE, origin=origin, role=role)))
                with self.assertRaisesRegex(LedgerError, "original report or planning role"): l.handle(replacement())

    def test_controlled_replacement_rejects_pending_or_unsaved_even_with_audit_claim(self):
        for pending in (False, True):
            with self.subTest(pending=pending):
                l=Ledger(); l.handle(ev("b", "bind", **BASE))
                l.handle(ev("m", "mutate", tab_id="t1", artifact="report", revision=1, pending_writes=pending))
                with self.assertRaisesRegex(LedgerError, "pending transaction|unsaved revision"):
                    l.handle(replacement())
                l.handle(ev("c", "commit", tab_id="t1", saved_signal="saved", evidence_ref="tool://save/1"))
                self.assertTrue(l.handle(replacement("after-save"))["ok"])
                with self.assertRaisesRegex(LedgerError, "not reloaded"):
                    l.handle(ev("not-yet-verified", "verified"))
        for field in ("pending_writes", "transaction_pending"):
            l=Ledger(); l.handle(ev("b", "bind", **BASE))
            with self.assertRaisesRegex(LedgerError, "pending transaction"):
                l.handle(replacement(**{field: True}))

    def test_controlled_replacement_cannot_bypass_other_same_document_tab(self):
        for controller in ("executor", "other-task"):
            with self.subTest(controller=controller):
                l=Ledger(); l.handle(ev("b", "bind", **BASE))
                l.handle(ev("other", "bind", **dict(BASE, tab_id="other", controller=controller)))
                with self.assertRaisesRegex(LedgerError, "another active same-document tab"):
                    l.handle(replacement())
                l.handle(ev("m", "mutate", tab_id="other", artifact="report", revision=1, pending_writes=True))
                with self.assertRaisesRegex(LedgerError, "pending transaction"):
                    l.handle(replacement("pending"))
        l=Ledger(); l.handle(ev("b", "bind", **BASE))
        l.handle(ev("other", "bind", **dict(BASE, tab_id="other", document_url="https://tenant.feishu.cn/wiki/other", controller="other-task")))
        self.assertTrue(l.handle(replacement())["ok"])

    def test_controlled_replacement_is_once_per_canonical_document_even_after_loss(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE)); l.handle(replacement())
        l.handle(ev("lost-new", "lost", tab_id="t2", inventory_checked=True, loss_evidence="tool://inventory-absent"))
        with self.assertRaisesRegex(LedgerError, "only one controlled replacement"):
            l.handle(replacement("again", tab_id="t3", document_url="https://tenant.feishu.cn/wiki/report?sheet=next#other"))

    def test_unusable_tab_is_not_lost_and_default_create_remains_strict(self):
        l=Ledger(); l.handle(ev("b", "bind", **BASE))
        with self.assertRaisesRegex(LedgerError, "must not be represented as lost"):
            l.handle(ev("fake-loss", "lost", tab_id="t1", reason="current_tab_unusable",
                inventory_checked=True, loss_evidence="control failed but tab still exists"))
        self.assertFalse(l.tabs["t1"]["lost"]); self.assertFalse(l.tabs["t1"]["closed"])
        event = replacement("default-create"); event.pop("reason"); event.pop("recovery"); event["no_reusable_tab"] = True
        with self.assertRaisesRegex(LedgerError, "active reusable tab already exists"): l.handle(event)
        self.assertTrue(l.handle(replacement())["ok"])

if __name__ == "__main__": unittest.main()
