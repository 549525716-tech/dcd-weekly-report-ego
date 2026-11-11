#!/usr/bin/env python3
"""Executable dispatch boundary for the weekly CUA adapter.

No browser is controlled here. weekly_ui_executor.mjs consumes a single-use
dispatch ticket and sends its returned payload, rather than an agent closure.
Checks run on every invocation; they cannot interrupt a host tool that is hung.
"""
from __future__ import annotations

import argparse
import contextlib
import copy
import hashlib
import io
import json
import math
import sys
import time
import uuid
from pathlib import Path
from datetime import datetime, timezone
from types import SimpleNamespace

import run_weekly_batch as batch
from check_write_intent import _manifest_payload
from resolve_continuation import resolve_continuation


class RuntimeError_(Exception):
    pass


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def read_json(path):
    value = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise RuntimeError_("expected JSON object")
    return value


class Runtime:
    def __init__(self, state, continuation, *, clock=time.time):
        self.state_path = Path(state).resolve()
        self.continuation_path = Path(continuation).resolve()
        self.path = self.state_path.with_suffix(self.state_path.suffix + ".runtime.json")
        self.clock = clock

    def now(self):
        value = self.clock()
        if type(value) not in (int, float) or not math.isfinite(value):
            raise RuntimeError_("invalid clock")
        return value

    def load(self):
        state = batch._load_state(self.state_path)
        batch._validate_integrity(state)
        if self.path.exists():
            rt = read_json(self.path)
            if rt.get("run_id") != state["run_id"] or rt.get("identity") != state["run_identity"]:
                raise RuntimeError_("runtime identity mismatch")
        else:
            now = self.now()
            rt = {"schema": "weekly-execution-runtime.v1", "run_id": state["run_id"],
                  "identity": state["run_identity"], "started_at": now,
                  "last_progress_at": now, "tickets": {}, "events": [],
                  "questions_sent": {}, "incident": None}
        self.reconcile_done_tickets(state, rt)
        binding = batch._validate_binding_chain(state)
        if rt.get("binding") != binding:
            # Queue is saved first during rebind. If the process died between
            # files, its sealed transition is authoritative, never old tickets.
            for token in rt["tickets"].values():
                if token["status"] != "DONE":
                    token.update(status="REVOKED", revoked_by=binding and binding["transition_sha256"])
            rt["binding"] = binding
        return state, rt

    def reconcile_done_tickets(self, state, rt):
        """Finish only a proven queue commit whose companion save was lost.

        Queue record is durable before the runtime companion. A crash between
        these two saves must not strand an old unsettled ticket forever, nor
        re-arm it. Revalidate the actual persisted receipt and the exact
        attempt/preflight/payload before closing that companion ticket.
        """
        by_key = {task["task_key"]: task for task in state["tasks"]}
        for key, token in rt["tickets"].items():
            task = by_key.get(token.get("task_key"))
            if (token.get("status") == "DONE" or task is None or task["status"] != "done"
                    or token.get("attempt") != task["attempts"]):
                continue
            if (token.get("status") not in ("DISPATCHED", "UNCERTAIN", "REVOKED")
                    or (token["status"] in ("UNCERTAIN", "REVOKED") and token.get("settled") is not True)
                    or token.get("preflight_digest") != digest(task.get("preflight_observation"))
                    or token.get("action_digest") != digest(self.action(task))):
                raise RuntimeError_("DONE queue receipt cannot reconcile an unproven runtime attempt")
            unique_key, _ = self.ticket_for(rt, task)
            if unique_key != key:
                raise RuntimeError_("DONE queue receipt requires its unique runtime attempt")
            observation = task.get("postcheck_observation")
            if not isinstance(observation, dict):
                raise RuntimeError_("DONE queue receipt is missing its persisted postcheck")
            failures = batch._postcheck_errors(task, observation, failed_reobservation=bool(task.get("failure_history")))
            if failures:
                raise RuntimeError_("DONE queue receipt no longer validates: " + "; ".join(failures))
            token.update(status="DONE", settled=True, result_ref=observation.get("observed_result_ref"))
            rt["last_progress_at"] = self.now()
            rt["incident"] = None
            self.event(rt, "local_effect_reconciled", ticket=key, task_key=task["task_key"],
                       evidence=observation.get("observed_result_ref"), no_write=True)

    def save(self, rt):
        batch._atomic_save(self.path, rt)

    def event(self, rt, kind, **data):
        rt["events"].append({"at": self.now(), "kind": kind, **data})

    def continuation(self, state):
        request = read_json(self.continuation_path)
        # Accept a run request envelope or a directly saved continuation packet.
        packet = request.get("continuation", request)
        if "mode" in request and request["mode"] != state.get("mode", "full_week"):
            raise RuntimeError_("current request mode differs from the active execution plan")
        if state.get("plan_variant") == "bounded_update":
            self.check_update_authorization(state, request, packet)
        expected = state["run_identity"]
        identity = packet.get("identity", {})
        if any(identity.get(k) != expected[k] for k in ("owner", "report_url")) or identity.get("period") != expected["target_period"]:
            raise RuntimeError_("continuation must bind the current owner, document and exact target_period")
        return resolve_continuation(packet)

    def check_update_authorization(self, state, request, packet):
        """Current request must authorize these exact points, not just this week.

        This is a comparison against a separately prepared CURRENT request. Its
        authority/evidence still must originate in the user request, never be
        manufactured by copying an obsolete plan into a new authorization file.
        """
        identity = state["run_identity"]
        if ("continuation" not in request or request.get("mode") != state["mode"]
                or request.get("scope_revision") != identity["scope_revision"]
                or request.get("target_cutoff") != identity["target_cutoff"]
                or packet.get("authorization_ref") != state["authorization_ref"]):
            raise RuntimeError_("current update authorization/mode/revision/cutoff differs from the frozen plan")
        if state.get("mode") == "existing_draft" and request.get("draft_preflight") != state.get("draft_preflight"):
            raise RuntimeError_("current existing_draft preflight differs from the frozen actual draft evidence")
        expected = []
        for task in state["tasks"]:
            intent, target = task["intent"], task["verified_target"]
            item = {"task_key": task["task_key"], "recipe_id": intent["recipe_id"],
                    "scope": target["scope"], "owner": target["owner"]}
            if "sheet" in target:
                item.update(sheet=target["sheet"], range=target["range"])
            if task["stage"] == "sync":
                item["owner_cell"] = intent["owner_identity"]["cell"]
            expected.append(item)
        if request.get("authorized_tasks") != expected:
            raise RuntimeError_("current authorized task/sheet/range differs from the frozen update plan")
        # Do not silently discard a legacy planner target that contradicts the
        # new explicit task list. Multi-target requests use authorized_tasks.
        if "verified_target" in request:
            target = request["verified_target"]
            if not isinstance(target, dict) or len(expected) != 1 or "sheet" not in expected[0]:
                raise RuntimeError_("legacy verified_target is ambiguous for this update")
            item = expected[0]
            projected = {"url": item["scope"]["url"], "owner": item["owner"],
                         "period": item["scope"]["week"], "sheet": item["sheet"], "range": item["range"]}
            if any(target.get(key) != value for key, value in projected.items()):
                raise RuntimeError_("current verified_target conflicts with authorized update tasks")

    def elapsed_status(self, rt):
        now = self.now()
        inc = rt.get("incident")
        # A clock rollback must not silently renew a lease or make a ticket fresh.
        if now < rt["last_progress_at"] or (inc and now < inc["last_evidence_at"]):
            return "CLOCK_ERROR"
        if inc and now - inc["last_evidence_at"] >= 300:
            return "STOP_NO_PROGRESS"
        if now - rt["last_progress_at"] >= 120:
            return "DIAGNOSE"
        return "CONTINUE"

    def current(self, state):
        index = batch._current_index(state)
        return state["tasks"][index] if index is not None else None

    def effective_intent(self, task):
        helper = getattr(batch, "effective_runtime_intent", None)
        return helper(task, "preflight") if helper else copy.deepcopy(task["intent"])

    def action(self, task):
        intent = self.effective_intent(task)
        if intent["recipe_id"] == "prose_inline_v1":
            if "prose_style_action" in intent:
                if task.get("bounded_repair", {}).get("kind") != "style_only":
                    raise RuntimeError_("style action requires the sealed style-only recovery review")
                return {"kind": "prose_style", **intent["prose_style_action"]}
            payload = intent.get("replacement_text")
            if not isinstance(payload, str):
                raise RuntimeError_("prose replacement missing")
            action = {"kind": "prose", "payload": payload}
        elif intent["recipe_id"] == "sheet_values_v1":
            errors = []
            payload, fmt = _manifest_payload(intent, errors)
            if errors or not isinstance(payload, str) or fmt != "tsv":
                raise RuntimeError_("file-bound TSV payload invalid: " + "; ".join(errors))
            action = {"kind": "sheet", "payload": payload}
        else:
            raise RuntimeError_("recipe has no automated sender; use its existing gated native procedure")
        return action

    def view(self, state, rt):
        if state.get("dependency_reviews") or any("transport_repair" in t for t in state["tasks"]):
            batch.resume.inflight_barrier(state, rt)
        decision = self.continuation(state)
        task = self.current(state)
        timing = self.elapsed_status(rt)
        result = {"runtime": {"timing_status": timing, "last_progress_at": rt["last_progress_at"],
                               "incident": rt["incident"], "ticket": None, "binding": rt.get("binding")}, "continuation": decision,
                  "questions": [x for x in decision["user_action"]
                                if rt["questions_sent"].get(x["id"]) != digest(x)]}
        if decision["status"] != "CONTINUE":
            result["status"] = decision["status"]
        elif task is None:
            if state.get("plan_variant") == "copy_bootstrap" and state.get("attached_plan_file") is None:
                result["status"] = "WAIT_FOR_DATA"
            else:
                # Same final consumer gate as runner next; a runtime-only caller
                # must not bypass rejected canonical readbacks at queue end.
                batch._validate_canonical_consumers(state["tasks"], final=True)
                result["status"] = "READY_FOR_FINAL_QA"
        elif task["status"] != "outstanding":
            result["status"] = "AUDIT_PENDING" if task["status"] == "pending" else "BLOCKED"
        elif timing != "CONTINUE":
            result["status"] = timing
        else:
            result["status"] = "NEXT_TASK"
        if task:
            result["current"] = batch._task_result(task)
            result["current"]["runtime_intent"] = self.effective_intent(task)
            result["current"]["queue_status"] = task["status"]
            result["current"]["failure_evidence"] = task.get("failure", {}).get("evidence")
            matching = [key for key, token in rt["tickets"].items()
                        if token["task_key"] == task["task_key"] and token["attempt"] == task["attempts"]]
            if len(matching) == 1:
                result["runtime"]["ticket"] = matching[0]
            if task["intent"]["recipe_id"] in ("prose_inline_v1", "sheet_values_v1"):
                result["action"] = self.action(task)
        return result

    def inspect(self):
        with batch._operation_lock(self.path):
            state, rt = self.load()
            result = self.view(state, rt)
            self.save(rt)
            return result

    def runner(self, command, *, observation=None, **kwargs):
        args = SimpleNamespace(state=str(self.state_path), **kwargs)
        if observation is not None:
            args.observation = "-"
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            if observation is None:
                code = getattr(batch, "cmd_" + command)(args)
            else:
                old = sys.stdin
                try:
                    sys.stdin = io.StringIO(json.dumps(observation, ensure_ascii=False))
                    code = getattr(batch, "cmd_" + command)(args)
                finally:
                    sys.stdin = old
        result = json.loads(out.getvalue())
        if code:
            raise RuntimeError_(json.dumps(result, ensure_ascii=False))
        return result

    def begin(self, observation):
        with batch._operation_lock(self.path):
            state, rt = self.load()
            stage_gate_checked_at = self.now()
            view = self.view(state, rt)
            if view["status"] != "NEXT_TASK":
                return view
            task = self.current(state)
            if observation.get("task_key") != task["task_key"]:
                raise RuntimeError_("stale task: no UI action permitted")
            action = self.action(task)  # reject unsupported recipe BEFORE pending
            self.runner("begin", observation=observation)
            state = batch._load_state(self.state_path)
            task = self.current(state)
            ticket = uuid.uuid4().hex
            rt["tickets"][ticket] = {
                "task_key": task["task_key"], "attempt": task["attempts"],
                "intent_digest": digest(self.effective_intent(task)), "action_digest": digest(action),
                "preflight_digest": digest(task["preflight_observation"]),
                "binding_digest": digest(task.get("runtime_binding") if task.get("runtime_locator") is not None else None),
                "stage_gate_checkpoint": {"checked_at": stage_gate_checked_at,
                    "last_progress_at": rt["last_progress_at"], "incident_digest": digest(rt.get("incident"))},
                "created_at": self.now(), "status": "PREPARED", "settled": False}
            self.event(rt, "prepared", ticket=ticket, task_key=task["task_key"])
            self.save(rt)
            return {"status": "PREPARED", "ticket": ticket}

    def claim(self, ticket, binding=None, paste_control=None):
        # Serialize the final queue read + ticket consumption with the queue's
        # own fail/recover/begin/record commands, not just other runtime calls.
        # Lock order is always companion -> queue. No runner command is called
        # inside this section (those commands acquire the queue lock themselves).
        with batch._operation_lock(self.path), batch._operation_lock(self.state_path):
            state, rt = self.load()
            if state.get("dependency_reviews") or any("transport_repair" in t for t in state["tasks"]):
                batch.resume.inflight_barrier(state, rt)
            decision = self.continuation(state)
            if decision["status"] != "CONTINUE":
                return {"status": decision["status"], "continuation": decision}
            token = rt["tickets"].get(ticket)
            timing = self.elapsed_status(rt)
            # The 120-second stage guard admits a transaction at begin; it is
            # not a second deadline inside that transaction's existing 15-second
            # preflight lease. Only a newly checkpointed, still-fresh PREPARED
            # ticket may cross this boundary. Do not renew last_progress_at,
            # bypass STOP/CLOCK_ERROR, or grandfather old/uncertain tickets.
            checkpoint = (token or {}).get("stage_gate_checkpoint", {})
            checked_at = checkpoint.get("checked_at")
            if (timing == "DIAGNOSE" and token and token["status"] == "PREPARED"
                    and type(checked_at) in (int, float) and math.isfinite(checked_at)
                    and 0 <= self.now() - checked_at <= 15
                    and 0 <= checked_at - rt["last_progress_at"] < 120
                    and checkpoint.get("last_progress_at") == rt["last_progress_at"]
                    and checkpoint.get("incident_digest") == digest(rt.get("incident"))):
                timing = "CONTINUE"
            if timing != "CONTINUE":
                return {"status": timing}
            task = self.current(state)
            if not token or token["status"] != "PREPARED":
                raise RuntimeError_("ticket already consumed or unknown; audit, never replay")
            task_binding = task.get("runtime_binding") if task and task.get("runtime_locator") is not None else None
            if binding != task_binding or token.get("binding_digest") != digest(task_binding):
                raise RuntimeError_("stale actor/session/tab/binding epoch; no UI action permitted")
            if not 0 <= self.now() - token["created_at"] <= 15:
                raise RuntimeError_("preflight expired; audit pending action before rearming")
            if not task or task["status"] != "pending" or task["task_key"] != token["task_key"] or task["attempts"] != token["attempt"]:
                raise RuntimeError_("pending task/attempt changed")
            action = self.action(task)
            if (digest(self.effective_intent(task)) != token["intent_digest"]
                    or digest(action) != token["action_digest"]
                    or digest(task["preflight_observation"]) != token["preflight_digest"]):
                raise RuntimeError_("frozen task/source/selection changed")
            recorded_control = task["preflight_observation"].get("observed_paste_control")
            if paste_control != recorded_control:
                raise RuntimeError_("dispatch Paste control differs from the fresh sealed preflight")
            if recorded_control is not None:
                batch.resume.paste_control(self.effective_intent(task), recorded_control)
            # Persist before returning the action. Lost output is uncertain, not unused.
            token.update(status="DISPATCHED", dispatched_at=self.now())
            self.event(rt, "dispatched", ticket=ticket, task_key=task["task_key"],
                       action_kind=action["kind"])
            self.save(rt)
            current = batch._task_result(task)
            current["runtime_intent"] = self.effective_intent(task)
            return {"status": "DISPATCH_ONCE", "action": action, "current": current}

    def ticket_for(self, rt, task):
        candidates = [(key, val) for key, val in rt["tickets"].items()
                      if val["task_key"] == task["task_key"] and val["attempt"] == task["attempts"]]
        if len(candidates) != 1:
            raise RuntimeError_("no unique runtime dispatch ticket for current attempt")
        return candidates[0]

    def record(self, observation):
        with batch._operation_lock(self.path):
            state, rt = self.load()
            task = self.current(state)
            if not task or task["task_key"] != observation.get("task_key"):
                raise RuntimeError_("record task mismatch")
            key, token = self.ticket_for(rt, task)
            if token["status"] not in ("DISPATCHED", "UNCERTAIN", "REVOKED"):
                raise RuntimeError_("cannot record an unsent action")
            if token["status"] in ("UNCERTAIN", "REVOKED") and not token["settled"]:
                raise RuntimeError_("uncertain call must be settled/audited before record")
            if token["status"] == "REVOKED" and token.get("revoked_by") != (rt.get("binding") or {}).get("transition_sha256"):
                raise RuntimeError_("revoked ticket does not belong to the active reviewed binding transition")
            result = self.runner("record", observation=observation)
            token.update(status="DONE", settled=True, result_ref=observation.get("observed_result_ref"))
            rt["last_progress_at"] = self.now()
            rt["incident"] = None
            self.event(rt, "local_effect_verified", ticket=key, task_key=task["task_key"],
                       evidence=observation.get("observed_result_ref"),
                       action_kind=self.action(task)["kind"])
            self.save(rt)
            return result

    def rebind(self, review):
        """Rebase locators only, after a settled-call audit. Never rearm work."""
        with batch._operation_lock(self.path), batch._operation_lock(self.state_path):
            state, rt = self.load()
            if state.get("mode") == "existing_draft":
                raise RuntimeError_("existing_draft rebind is unsupported; stop and audit the current session")
            if self.continuation(state)["status"] != "CONTINUE":
                raise RuntimeError_("current continuation does not authorize this same run")
            if review.get("expected_state_sha256") != batch._sha256(self.state_path):
                raise RuntimeError_("rebind review is stale: queue state changed since review")
            chain = state.get("binding_chain", [])
            previous = chain[-1]["sha256"] if chain else None
            if (review.get("previous_transition_sha256") != previous
                    or review.get("from_binding") != rt.get("binding")):
                raise RuntimeError_("rebind review does not start from the current binding epoch")
            if chain and [review.get(k) for k in ("baseline_target", "baseline_source", "baseline_target_native")] != [
                    chain[0]["review"].get(k) for k in ("baseline_target", "baseline_source", "baseline_target_native")]:
                raise RuntimeError_("original before-evidence baseline cannot be replaced")
            if rt.get("binding") and all(review.get("to_binding", {}).get(k) == rt["binding"].get(k)
                    for k in ("actor_id", "session_id", "tab_id")):
                raise RuntimeError_("rebind requires a newly observed session/tab identity")
            for token in rt["tickets"].values():
                if token["status"] not in ("DONE", "REVOKED") and token.get("settled") is not True:
                    raise RuntimeError_("unsettled runtime ticket must be audited before rebind")
            current = self.current(state)
            if current and current["status"] == "pending":
                _, pending = self.ticket_for(rt, current)
                if pending.get("settled") is not True or not pending.get("audit_ref"):
                    raise RuntimeError_("pending queue action needs its durable settled-call audit first")
            # Keep reviews made for prior epochs immutable. Rebase an active
            # repair only after it has finished; do not rewrite its audited scope.
            if any(t["status"] != "done" and ("bounded_repair" in t or "span_refinement" in t) for t in state["tasks"]):
                raise RuntimeError_("an active span/style recovery must settle before another binding transition")
            locators, observed_at = batch._binding_projection(state, review)
            age = self.now() - observed_at.timestamp()
            # ISO timestamps have microsecond precision while clocks may carry
            # sub-microsecond fractions; tolerate only that serialization noise.
            if not -0.001 <= age <= 120:
                raise RuntimeError_("binding snapshot is stale or future-dated; take fresh actual identity evidence")
            entry = {"epoch": len(chain) + 1, "at": datetime.fromtimestamp(self.now(), timezone.utc).isoformat(),
                     "review": copy.deepcopy(review), "intent_sha256": batch._original_task_digest(state),
                     "progress_checkpoint": batch._binding_progress_checkpoint(state),
                     "preserve_done_bindings": True}
            entry["sha256"] = digest(entry)
            binding = dict(review["to_binding"], epoch=entry["epoch"], transition_sha256=entry["sha256"])
            state.setdefault("binding_chain", []).append(entry)
            for task in state["tasks"]:
                if task["task_key"] in locators and not (task["status"] == "done" and "runtime_locator" in task):
                    task["runtime_locator"] = locators[task["task_key"]]
                    task["runtime_binding"] = binding
            batch._validate_integrity(state)
            for token in rt["tickets"].values():
                if token["status"] != "DONE":
                    token.update(status="REVOKED", revoked_by=entry["sha256"])
            rt["binding"] = binding
            rt["last_progress_at"] = self.now()
            if rt.get("incident"):
                rt["incident"]["last_evidence_at"] = self.now()
                rt["incident"]["evidence"].append(review["fresh_snapshot"]["path"])
            self.event(rt, "binding_rebased", epoch=entry["epoch"], transition_sha256=entry["sha256"],
                       evidence=review["fresh_snapshot"], no_write=True)
            batch._atomic_save(self.state_path, state)
            self.save(rt)
            return {"status": "REBIND_REVIEWED_NO_WRITE", "binding": binding,
                    "current_status": current and current["status"],
                    "remaining_task_keys": [t["task_key"] for t in state["tasks"] if t["status"] != "done"]}

    def incident(self, reason, evidence):
        if not isinstance(reason, str) or not reason.strip() or not isinstance(evidence, str) or not evidence.strip():
            raise RuntimeError_("incident needs actual reason and evidence")
        with batch._operation_lock(self.path):
            state, rt = self.load()
            task = self.current(state)
            if rt["incident"] is None:
                rt["incident"] = {"started_at": self.now(), "last_evidence_at": self.now(),
                                  "reason": reason, "evidence": [evidence]}
            # Rewording an error or switching actor must not reset elapsed time.
            if task and task["status"] == "pending":
                try:
                    _, token = self.ticket_for(rt, task)
                    token["status"] = "UNCERTAIN"
                except RuntimeError_:
                    pass
            self.event(rt, "incident", reason=reason, evidence=evidence)
            self.save(rt)
            return {"status": "AUDIT_PENDING" if task and task["status"] == "pending" else self.elapsed_status(rt),
                    "questions_required": False, "incident": rt["incident"]}

    def audit(self, ticket, evidence, settled):
        if settled is not True or not isinstance(evidence, str) or not evidence.strip():
            raise RuntimeError_("audit requires explicit settled call and actual evidence")
        with batch._operation_lock(self.path):
            state, rt = self.load()
            token = rt["tickets"].get(ticket)
            task = self.current(state)
            if not token or not task or token["task_key"] != task["task_key"] or token["attempt"] != task["attempts"]:
                raise RuntimeError_("audit does not match current transaction")
            if token["status"] == "REVOKED" and (token.get("settled") is not True
                    or token.get("revoked_by") != (rt.get("binding") or {}).get("transition_sha256")):
                raise RuntimeError_("revoked audit requires a prior settled audit and the current reviewed binding transition")
            if token["status"] not in ("DISPATCHED", "UNCERTAIN", "PREPARED", "REVOKED"):
                raise RuntimeError_("ticket not auditable")
            token.update(settled=True, audit_ref=evidence)
            self.event(rt, "audit", ticket=ticket, evidence=evidence)
            self.save(rt)
            return {"status": "AUDITED_NOT_RETRY_AUTHORIZED", "ticket": ticket}

    def diagnostic(self, evidence, finding):
        if not all(isinstance(x, str) and x.strip() for x in (evidence, finding)):
            raise RuntimeError_("diagnostic needs a new observation and concrete finding")
        with batch._operation_lock(self.path):
            _, rt = self.load()
            if any(e.get("evidence") == evidence for e in rt["events"]):
                raise RuntimeError_("repeated evidence is not new progress")
            self.event(rt, "diagnostic_progress", evidence=evidence, finding=finding)
            rt["last_progress_at"] = self.now()
            if rt["incident"]:
                rt["incident"]["last_evidence_at"] = self.now()
                rt["incident"]["evidence"].append(evidence)
            self.save(rt)
            return {"status": "DIAGNOSTIC_RECORDED_NOT_RETRY_AUTHORIZED"}

    def question_sent(self, issue_id, evidence):
        if not isinstance(evidence, str) or not evidence.strip():
            raise RuntimeError_("actual question tool reference required")
        with batch._operation_lock(self.path):
            state, rt = self.load()
            decision = self.continuation(state)
            item = next((x for x in decision["user_action"] if x["id"] == issue_id), None)
            if item is None:
                raise RuntimeError_("routine/technical/internal issue cannot become a user question")
            if rt["questions_sent"].get(issue_id) == digest(item):
                raise RuntimeError_("same question already sent")
            rt["questions_sent"][issue_id] = digest(item)
            self.event(rt, "question_sent", issue_id=issue_id, evidence=evidence)
            self.save(rt)
            return {"status": "WAITING_FOR_SUBSTANTIVE_USER_ACTION"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--state", required=True)
    p.add_argument("--continuation", required=True)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("inspect")
    for name in ("begin", "record"):
        sub.add_parser(name).add_argument("--observation", required=True)
    claim = sub.add_parser("claim"); claim.add_argument("--ticket", required=True)
    claim.add_argument("--binding", help="actual binding JSON file, or - for stdin; required after rebind")
    claim.add_argument("--paste-control", help="inline native Paste control JSON; must match preflight")
    sub.add_parser("rebind").add_argument("--review", required=True)
    incident = sub.add_parser("incident")
    incident.add_argument("--reason", required=True); incident.add_argument("--evidence", required=True)
    audit = sub.add_parser("audit")
    audit.add_argument("--ticket", required=True); audit.add_argument("--evidence", required=True)
    audit.add_argument("--settled", action="store_true")
    diagnostic = sub.add_parser("diagnostic")
    diagnostic.add_argument("--evidence", required=True); diagnostic.add_argument("--finding", required=True)
    question = sub.add_parser("question-sent")
    question.add_argument("--issue-id", required=True); question.add_argument("--evidence", required=True)
    args = p.parse_args()
    r = Runtime(args.state, args.continuation)
    try:
        if args.command in ("begin", "record"):
            obs = json.load(sys.stdin) if args.observation == "-" else read_json(args.observation)
            result = getattr(r, args.command)(obs)
        elif args.command == "inspect": result = r.inspect()
        elif args.command == "claim":
            binding = (json.load(sys.stdin) if args.binding == "-" else read_json(args.binding)) if args.binding else None
            result = r.claim(args.ticket, binding, json.loads(args.paste_control) if args.paste_control else None)
        elif args.command == "rebind": result = r.rebind(read_json(args.review))
        elif args.command == "incident": result = r.incident(args.reason, args.evidence)
        elif args.command == "audit": result = r.audit(args.ticket, args.evidence, args.settled)
        elif args.command == "diagnostic": result = r.diagnostic(args.evidence, args.finding)
        else: result = r.question_sent(args.issue_id, args.evidence)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (RuntimeError_, batch.BatchError, ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({"status": "BLOCKED", "error": str(exc)}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
