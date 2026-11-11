#!/usr/bin/env python3
"""Validate browser-session lifecycle events before a UI action is attempted.

This is a local preflight ledger; it does not control or intercept CUA/browser
operations and therefore cannot prove web persistence.
"""
import argparse, json, sys
from urllib.parse import urlsplit

ROLES = {"report", "planning", "source", "qa", "probe"}
ORIGINS = {"user_existing", "run_created", "qa_fallback", "link_probe"}
RELOAD_REASONS = {"final_verify", "after_repair", "load_recovery"}
RELOAD_METHODS = {"browser_api", "browser_toolbar"}
KINDS = {"bind", "create", "read", "lease_transfer", "mutate", "commit", "reload", "close", "lost", "verified"}


def nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def canonical(url):
    p = urlsplit(url)
    if p.scheme.lower() not in {"http", "https"} or not p.netloc or not p.path:
        raise ValueError("invalid document_url")
    base = f"{p.scheme.lower()}://{p.netloc.lower()}{p.path.rstrip('/') or '/'}"
    host = (p.hostname or "").lower()
    if (host == "feishu.cn" or host.endswith(".feishu.cn")) and p.path.startswith(("/wiki/", "/docx/", "/sheets/")):
        return base
    return base + (("?" + p.query) if p.query else "") + (("#" + p.fragment) if p.fragment else "")


class LedgerError(Exception):
    pass


class Ledger:
    def __init__(self, state="in_progress"):
        if state not in {"in_progress", "VERIFIED"}:
            raise ValueError("state must be in_progress or VERIFIED")
        self.state, self.tabs, self.dirty, self.committed = state, {}, {}, {}
        self.reloaded, self.readbacks = {}, {}
        self.last_written, self.recovery_stages, self.events = {}, {}, []
        self.qa_fallback_docs, self.verified_boundary = set(), False
        self.replacement_docs = {}
        self.ids = set()

    def fail(self, eid, msg):
        raise LedgerError(f"{eid}: {msg}")

    def require_id(self, event):
        eid = event.get("event_id")
        if not isinstance(eid, str) or not eid.strip():
            raise LedgerError("<missing-event_id>: event_id is required")
        if eid in self.ids:
            self.fail(eid, "duplicate event_id")
        self.ids.add(eid)
        return eid

    def handle(self, event):
        if not isinstance(event, dict):
            raise LedgerError("<invalid>: event must be an object")
        eid = self.require_id(event)
        kind = event.get("kind")
        if kind not in KINDS:
            self.fail(eid, f"unknown kind: {kind}")
        fn = getattr(self, f"_{kind}")
        try:
            detail = fn(event, eid)
        except LedgerError:
            raise
        except (KeyError, ValueError, TypeError) as exc:
            self.fail(eid, str(exc))
        result = {"event_id": eid, "kind": kind, "ok": True}
        if detail:
            result["detail"] = detail
        self.events.append(result)
        return result

    def _bind(self, e, eid):
        required = ("tab_id", "browser_id", "document_url", "origin", "role")
        if any(k not in e for k in required): self.fail(eid, "bind requires tab_id/browser_id/document_url/origin/role")
        if e["origin"] not in ORIGINS or e["role"] not in ROLES: self.fail(eid, "invalid origin or role")
        doc = canonical(e["document_url"]); key = e["tab_id"]
        old = self.tabs.get(key)
        if old:
            if old["closed"] or old.get("lost"): self.fail(eid, "closed or lost tab cannot be rebound or revived")
            if old["browser_id"] != e["browser_id"] or old["document"] != doc or old["origin"] != e["origin"] or old["role"] != e["role"]:
                self.fail(eid, "rebind cannot change tab browser or document")
            return {"reused": True, "document": doc}
        self.tabs[key] = {"browser_id": e["browser_id"], "document": doc,
                          "origin": e["origin"], "role": e["role"], "pending": False,
                          "closed": False, "lost": False, "leases": [e.get("controller", "executor")]}
        return {"reused": False, "document": doc}

    def _create(self, e, eid):
        if e.get("reason") == "current_tab_unusable" or "recovery" in e:
            return self._create_replacement(e, eid)
        if not e.get("inventory_checked") or not e.get("no_reusable_tab"):
            self.fail(eid, "create requires inventory_checked and no_reusable_tab")
        required = ("tab_id", "browser_id", "document_url", "origin", "role")
        if any(k not in e for k in required): self.fail(eid, "create requires tab identity")
        if e["origin"] not in ORIGINS or e["role"] not in ROLES: self.fail(eid, "invalid origin or role")
        if e["origin"] == "user_existing": self.fail(eid, "create cannot claim user_existing origin")
        if e["origin"] == "qa_fallback" and not e.get("session_isolation_evidence"):
            self.fail(eid, "qa_fallback requires session_isolation_evidence")
        doc = canonical(e["document_url"])
        if e["origin"] == "qa_fallback" and doc in self.qa_fallback_docs:
            self.fail(eid, "only one QA fallback is allowed per document")
        if any(not t["closed"] and t["document"] == doc for t in self.tabs.values()):
            if not (e["origin"] == "qa_fallback" and e.get("session_isolation_evidence")):
                self.fail(eid, "active reusable tab already exists for document")
            if any(t["origin"] == "qa_fallback" and t["document"] == doc and not t["closed"] for t in self.tabs.values()):
                self.fail(eid, "only one persistent isolated QA tab is allowed")
        if e["tab_id"] in self.tabs: self.fail(eid, "tab_id already bound")
        self.tabs[e["tab_id"]] = {"browser_id": e["browser_id"], "document": doc,
            "origin": e["origin"], "role": e["role"], "pending": False,
            "closed": False, "lost": False, "leases": [e.get("controller", "executor")]}
        if e["origin"] == "qa_fallback": self.qa_fallback_docs.add(doc)
        return {"created": True, "document": doc}

    def _create_replacement(self, e, eid):
        """Check declared recovery evidence, not browser state or authorization truth."""
        if e.get("reason") != "current_tab_unusable":
            self.fail(eid, "replacement requires reason=current_tab_unusable")
        if e.get("inventory_checked") is not True:
            self.fail(eid, "replacement requires inventory_checked=true")
        if "no_reusable_tab" in e and e["no_reusable_tab"] is not False:
            self.fail(eid, "replacement must not claim no_reusable_tab")
        recovery = e.get("recovery")
        if not isinstance(recovery, dict):
            self.fail(eid, "replacement requires a recovery evidence object")
        refs = ("original_tab_id", "authorization_ref", "failure_evidence", "safe_state_ref")
        if any(not nonblank(recovery.get(key)) for key in refs):
            self.fail(eid, "replacement requires original_tab_id, authorization_ref, failure_evidence and safe_state_ref")
        if recovery.get("old_controller_quiesced") is not True or recovery.get("pending_writes_audited") is not True:
            self.fail(eid, "replacement requires old_controller_quiesced=true and pending_writes_audited=true")
        if recovery.get("ownership_conflict") is not False:
            self.fail(eid, "replacement requires known ownership_conflict=false")
        required = ("tab_id", "browser_id", "document_url", "controller")
        if any(not nonblank(e.get(key)) for key in required):
            self.fail(eid, "replacement requires tab identity and an explicit controller")
        if e.get("origin") != "run_created" or e.get("role") not in {"report", "planning"}:
            self.fail(eid, "replacement must be run_created with report or planning role")
        doc = canonical(e["document_url"])
        if doc in self.replacement_docs:
            self.fail(eid, "only one controlled replacement is allowed per document")
        if e["tab_id"] in self.tabs:
            self.fail(eid, "tab_id already bound")
        original_id = recovery["original_tab_id"]
        original = self.tabs.get(original_id)
        if not original or original["closed"] or original.get("lost"):
            self.fail(eid, "replacement requires an existing registered original tab, not a closed or lost tab")
        if original["document"] != doc:
            self.fail(eid, "replacement must use the original canonical document")
        if original["origin"] not in {"user_existing", "run_created"} or original["role"] != e["role"]:
            self.fail(eid, "replacement must preserve the original report or planning role")
        if original.get("superseded_by"):
            self.fail(eid, "original tab already has a controlled replacement")
        holder = original["leases"][-1]
        if not nonblank(holder) or e["controller"] != holder:
            self.fail(eid, "replacement controller must match the original current holder")
        same_doc = [(key, tab) for key, tab in self.tabs.items() if tab["document"] == doc]
        if any(tab["pending"] for _, tab in same_doc) or e.get("pending_writes") or e.get("transaction_pending"):
            self.fail(eid, "same-document pending transaction blocks replacement")
        if self.unsaved(doc):
            self.fail(eid, "same-document unsaved revision blocks replacement")
        if any(key != original_id and not tab["closed"] for key, tab in same_doc):
            self.fail(eid, "another active same-document tab blocks replacement; ownership must be resolved first")
        # All checks precede state changes. The original page and every document-
        # level revision, readback and recovery stage stay intact.
        self.tabs[e["tab_id"]] = {"browser_id": e["browser_id"], "document": doc,
            "origin": e["origin"], "role": e["role"], "pending": False,
            "closed": False, "lost": False, "leases": [holder], "replaces_tab_id": original_id}
        original["superseded_by"] = e["tab_id"]
        self.replacement_docs[doc] = e["tab_id"]
        return {"created": True, "document": doc, "reason": "current_tab_unusable",
                "recovery": {key: recovery[key] for key in refs + (
                    "old_controller_quiesced", "pending_writes_audited", "ownership_conflict")}}

    def tab(self, e, eid):
        t = self.tabs.get(e.get("tab_id"))
        if not t or t["closed"] or t.get("lost"): self.fail(eid, "unknown, closed, or lost tab")
        return t

    def _read(self, e, eid):
        self.tab(e, eid)
        if e.get("purpose") != "post_reload_readback":
            return None
        artifact, revision = e.get("artifact"), e.get("revision")
        if not nonblank(artifact) or not isinstance(revision, int) or isinstance(revision, bool) or revision <= 0:
            self.fail(eid, "post_reload_readback requires artifact and positive integer revision")
        if not nonblank(e.get("tool_ref")):
            self.fail(eid, "post_reload_readback requires a traceable tool_ref")
        doc = self.doc_state(e["tab_id"], eid)
        if self.dirty.get(doc, {}).get(artifact) != revision:
            self.fail(eid, "readback revision is not the current dirty revision")
        if self.reloaded.get(doc, {}).get(artifact) != revision:
            self.fail(eid, "readback requires the same artifact revision to be reloaded first")
        self.readbacks.setdefault(doc, {})[artifact] = revision
        detail = {"artifact": artifact, "revision": revision, "readback": True}
        if isinstance(e.get("ranges"), list):
            detail["ranges"] = e["ranges"]
        return detail

    def doc_state(self, tab_id, eid):
        return self.tabs[tab_id]["document"]

    def unsaved(self, doc):
        return {
            artifact: revision for artifact, revision in self.dirty.get(doc, {}).items()
            if self.committed.get(doc, {}).get(artifact) != revision
        }

    def _lease_transfer(self, e, eid):
        t = self.tab(e, eid)
        if t["pending"] or e.get("transaction_pending") or any(x.get("pending") and x["document"] == t["document"] for x in self.tabs.values()): self.fail(eid, "same-document pending transaction blocks lease transfer")
        if self.unsaved(t["document"]): self.fail(eid, "same-document unsaved revision blocks lease transfer")
        target = e.get("controller")
        if not target: self.fail(eid, "controller is required")
        t["leases"].append(target)
        return {"controller": target}

    def _mutate(self, e, eid):
        t = self.tab(e, eid)
        if t.get("superseded_by"):
            self.fail(eid, "superseded original tab cannot mutate; use its authorized replacement")
        if t["origin"] == "qa_fallback" or t["role"] not in {"report", "planning"}:
            self.fail(eid, "source/QA/probe tabs cannot mutate")
        if any(x.get("pending") and x["document"] == t["document"] for x in self.tabs.values()):
            self.fail(eid, "same-document pending transaction blocks mutate")
        artifact, revision = e.get("artifact"), e.get("revision")
        if not artifact or not isinstance(revision, int) or isinstance(revision, bool) or revision <= 0:
            self.fail(eid, "mutate requires a positive integer artifact revision")
        doc = self.doc_state(e["tab_id"], eid)
        if revision <= self.last_written.get(doc, {}).get(artifact, 0): self.fail(eid, "artifact revision must increase")
        t["pending"] = bool(e.get("pending_writes", False)); self.verified_boundary = False
        self.last_written.setdefault(doc, {})[artifact] = revision
        self.dirty.setdefault(doc, {})[artifact] = revision
        self.readbacks.setdefault(doc, {}).pop(artifact, None)
        return {"artifact": artifact, "revision": revision}

    def _commit(self, e, eid):
        t = self.tab(e, eid)
        if t["origin"] == "qa_fallback" or t["role"] not in {"report", "planning"}:
            self.fail(eid, "source/QA/probe tabs cannot commit")
        save_evidence = nonblank(e.get("saved_signal")) and nonblank(e.get("evidence_ref"))
        audited_completion = e.get("transaction_status") == "completed" and nonblank(e.get("transaction_audit_ref"))
        if not (save_evidence or audited_completion):
            self.fail(eid, "commit requires saved_signal plus evidence_ref or completed transaction_audit_ref")
        doc = t["document"]
        unsaved = self.unsaved(doc)
        if not unsaved:
            self.fail(eid, "commit requires a current unsaved artifact revision")
        artifact, revision = e.get("artifact"), e.get("revision")
        target_supplied = artifact is not None or revision is not None
        if target_supplied:
            if not nonblank(artifact) or not isinstance(revision, int) or isinstance(revision, bool) or revision <= 0:
                self.fail(eid, "targeted commit requires artifact and positive integer revision")
            if unsaved.get(artifact) != revision:
                self.fail(eid, "commit target is not the current unsaved artifact revision")
            committed_now = {artifact: revision}
        else:
            if len(unsaved) != 1:
                self.fail(eid, "commit with multiple unsaved artifacts requires explicit artifact and revision")
            committed_now = dict(unsaved)
        self.committed.setdefault(doc, {}).update(committed_now)
        if not self.unsaved(doc):
            for tab in self.tabs.values():
                if tab["document"] == doc:
                    tab["pending"] = False
        return {"committed_revisions": committed_now, "evidence_route": "save" if save_evidence else "completed_transaction_audit"}

    def _reload(self, e, eid):
        t = self.tab(e, eid); reason = e.get("reason")
        if reason not in RELOAD_REASONS: self.fail(eid, "invalid reload reason")
        if e.get("method") not in RELOAD_METHODS:
            self.fail(eid, "reload method must be browser_api or browser_toolbar; keyboard shortcuts are mutations, not reload")
        if not nonblank(e.get("tool_ref")):
            self.fail(eid, "reload requires a traceable tool_ref")
        if any(k in e for k in ("keys", "shortcut", "hotkey", "key_combination")):
            self.fail(eid, "reload cannot contain a keyboard shortcut")
        if t["pending"] or e.get("pending_writes") or any(x.get("pending") and x["document"] == t["document"] for x in self.tabs.values()): self.fail(eid, "same-document pending_writes blocks reload")
        artifact, revision = e.get("artifact"), e.get("revision")
        if artifact is None or not isinstance(revision, int) or isinstance(revision, bool): self.fail(eid, "reload requires an integer artifact revision")
        doc = self.doc_state(e["tab_id"], eid)
        current = self.dirty.get(doc, {}).get(artifact)
        recovery_boot = reason == "load_recovery" and revision == 0 and current is None
        if (current is None and not recovery_boot) or (current is not None and (revision <= 0 or current != revision)):
            self.fail(eid, "reload revision is not the current dirty revision")
        if self.unsaved(doc):
            self.fail(eid, "same-document unsaved revision blocks reload")
        if not recovery_boot and self.committed.get(doc, {}).get(artifact) != revision:
            self.fail(eid, "reload requires the current artifact revision to be committed with save/audit evidence")
        prev = self.reloaded.get(doc, {}).get(artifact)
        if prev == revision and reason != "load_recovery": self.fail(eid, "duplicate reload for same artifact revision")
        if reason == "load_recovery":
            stage = e.get("stage")
            if not stage or not e.get("failure_evidence"): self.fail(eid, "load_recovery requires stage and failure_evidence")
            key = (doc, artifact, stage)
            if key in self.recovery_stages: self.fail(eid, "load_recovery already used for this stage")
            self.recovery_stages[key] = eid
        self.reloaded.setdefault(doc, {})[artifact] = revision
        self.readbacks.setdefault(doc, {}).pop(artifact, None)
        return {"artifact": artifact, "revision": revision}

    def _close(self, e, eid):
        t = self.tab(e, eid); reason = e.get("reason")
        if reason != "cleanup": self.fail(eid, "close reason must be cleanup")
        if t["pending"]: self.fail(eid, "pending transaction blocks close")
        if t["origin"] == "user_existing" or t["role"] in {"report", "planning"}:
            self.fail(eid, "user/report/planning pages must not be closed")
        if t["origin"] != "link_probe" and not self.verified_boundary: self.fail(eid, "cleanup requires verified boundary")
        if t["origin"] == "link_probe" and not e.get("verified"): self.fail(eid, "link_probe cleanup requires verified")
        t["closed"] = True
        return {"closed": True}

    def _lost(self, e, eid):
        t = self.tab(e, eid)
        if e.get("reason") == "current_tab_unusable" or "recovery" in e:
            self.fail(eid, "current_tab_unusable recovery must not be represented as lost")
        if not e.get("inventory_checked") or not e.get("loss_evidence"):
            self.fail(eid, "lost requires fresh inventory_checked and loss_evidence")
        if t["pending"]: self.fail(eid, "pending loss is fail-closed")
        t["lost"] = True; t["closed"] = True
        return {"lost": True}

    def _verified(self, e, eid):
        if any(t["pending"] for t in self.tabs.values() if not t["closed"]): self.fail(eid, "verified requires no pending transaction")
        for doc, arts in self.dirty.items():
            for artifact, revision in arts.items():
                if self.committed.get(doc, {}).get(artifact) != revision:
                    self.fail(eid, f"verified artifact not committed: {artifact}")
                if self.reloaded.get(doc, {}).get(artifact) != revision:
                    self.fail(eid, f"verified artifact not reloaded: {artifact}")
                if self.readbacks.get(doc, {}).get(artifact) != revision:
                    self.fail(eid, f"verified artifact has no post-reload readback: {artifact}")
        self.verified_boundary = True
        return {"verified": True}

    def process(self, data):
        if not isinstance(data, dict) or "events" not in data: raise ValueError("JSON requires events")
        state = data.get("state", self.state)
        if state not in {"in_progress", "VERIFIED"}: raise ValueError("state must be in_progress or VERIFIED")
        self.state = state
        results = []
        for event in data["events"]: results.append(self.handle(event))
        if self.state == "VERIFIED":
            eid = data["events"][-1].get("event_id", "<state>") if data["events"] else "<state>"
            if not self.verified_boundary: self.fail(eid, "VERIFIED requires an explicit verified event")
        return {"ok": True, "state": self.state, "results": results, "tabs": self.tabs}


def main(argv=None):
    p = argparse.ArgumentParser(); p.add_argument("--ledger"); p.add_argument("--self-test", action="store_true")
    args = p.parse_args(argv)
    if args.self_test:
        import unittest
        suite = unittest.defaultTestLoader.loadTestsFromName("test_browser_session_ledger")
        return 0 if unittest.TextTestRunner(verbosity=1).run(suite).wasSuccessful() else 1
    if not args.ledger: p.error("--ledger FILE or --self-test is required")
    try:
        with open(args.ledger, encoding="utf-8") as f: out = Ledger().process(json.load(f))
        print(json.dumps(out, ensure_ascii=False, indent=2)); return 0
    except (LedgerError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False)); return 2


if __name__ == "__main__": sys.exit(main())
