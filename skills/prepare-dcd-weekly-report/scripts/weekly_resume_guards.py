"""Pure validation for reviewed same-run scheduling and transport repairs.

No writes or UI calls. The existing queue owns locking, state and dispatch.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode()).hexdigest()


def file_hash(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def evidence(descriptor):
    if (not isinstance(descriptor, dict) or set(descriptor) != {"path", "sha256"}
            or not isinstance(descriptor["path"], str) or not Path(descriptor["path"]).is_absolute()
            or not Path(descriptor["path"]).is_file()
            or file_hash(descriptor["path"]) != descriptor["sha256"]):
        raise ValueError("resume evidence requires an existing absolute path and exact SHA-256")
    return Path(descriptor["path"])


def task_digest(state):
    return digest([{k: t[k] for k in ("task_key", "stage", "route_key", "intent")} for t in state["tasks"]])


def code_hashes():
    root = Path(__file__).parent
    return {name: file_hash(root / name) for name in
            ("weekly_ui_executor.mjs", "run_weekly_batch.py", "weekly_execution_runtime.py", "weekly_resume_guards.py", "weekly_native_resume.py")}


def authorization(review, state):
    auth = json.loads(evidence(review["authorization"]).read_text(encoding="utf-8"))
    identity = state["run_identity"]
    if (auth.get("schema") != "weekly-code-repair-resume-authorization.v1"
            or auth.get("run_id") != state["run_id"]
            or any(auth.get(a) != identity.get(b) for a, b in
                   (("owner", "owner"), ("cutoff", "target_cutoff"),
                    ("comparison_cutoff", "source_cutoff"), ("target_period", "target_period")))
            or auth.get("authorized", {}).get("repair_installed_sender_and_queue") is not True
            or auth.get("authorized", {}).get("resume_same_execution_state") is not True
            or not isinstance(auth.get("user_request"), str) or not auth["user_request"].strip()):
        raise ValueError("resume authorization does not bind this run/owner/period or same-state repair")


def review_base(review, state, state_path, schema):
    if (review.get("schema") != schema or review.get("expected_state_sha256") != file_hash(state_path)
            or review.get("task_digest") != task_digest(state)
            or not isinstance(review.get("decision_ref"), str) or not review["decision_ref"].strip()):
        raise ValueError("resume review is stale or does not bind the exact state/task set/decision")
    authorization(review, state)


def assert_quiescent(state, runtime=None):
    if any(t.get("status") not in {"done", "outstanding", "failed"} for t in state["tasks"]):
        raise ValueError("pending or unknown queue outcome cannot be isolated or repaired")
    if runtime is not None:
        if runtime.get("run_id") != state["run_id"] or runtime.get("identity") != state["run_identity"]:
            raise ValueError("resume runtime identity mismatch")
        for token in runtime.get("tickets", {}).values():
            if token.get("status") == "DONE":
                continue
            if (token.get("status") not in {"DISPATCHED", "UNCERTAIN", "REVOKED"}
                    or token.get("settled") is not True or not token.get("audit_ref")):
                raise ValueError("unsettled or unaudited runtime ticket cannot be bypassed")


def inflight_barrier(state, runtime):
    """Permit the current pending attempt, never an unrelated uncertain call."""
    pending = [t for t in state["tasks"] if t["status"] == "pending"]
    if len(pending) > 1 or any(t["status"] not in {"done", "pending", "outstanding", "failed"} for t in state["tasks"]):
        raise ValueError("unknown or multiple pending tasks block resumed dispatch")
    safe = dict(state, tasks=[dict(t, status="outstanding") if t in pending else t for t in state["tasks"]])
    rt = dict(runtime, tickets={key: token for key, token in runtime.get("tickets", {}).items()
        if not (pending and token.get("task_key") == pending[0]["task_key"]
                and token.get("attempt") == pending[0]["attempts"])})
    assert_quiescent(safe, rt)


def component(task):
    intent = task["intent"]
    scope = intent["scope"]
    target = (intent.get("native_table_cell", {}).get("table_record")
              or intent.get("ui_target_context", {}).get("record_id")
              or intent.get("target_table_id") or scope.get("anchor") or scope.get("sheet"))
    return scope.get("url"), scope.get("week"), target


def required_dependencies(state):
    """Conservative native ordering; explicit review may add, never remove."""
    result = {}
    for i, task in enumerate(state["tasks"]):
        result[task["task_key"]] = [prior["task_key"] for prior in state["tasks"][:i]
            if prior["stage"] == "copy" or component(prior) == component(task)
            or (prior["intent"]["recipe_id"] == "sheet_structure_v1"
                and task["intent"]["recipe_id"] != "sheet_structure_v1")]
    return result


def validate_graph(review, state):
    graph = review.get("depends_on")
    keys = [t["task_key"] for t in state["tasks"]]
    if not isinstance(graph, dict) or set(graph) != set(keys):
        raise ValueError("reviewed dependency graph must cover every frozen task, including failures and DONE")
    minimum = required_dependencies(state)
    for i, key in enumerate(keys):
        deps = graph[key]
        if (not isinstance(deps, list) or any(not isinstance(d, str) for d in deps)
                or len(deps) != len(set(deps)) or not set(deps) <= set(keys[:i])
                or not set(minimum[key]) <= set(deps)):
            raise ValueError("dependency graph omits copy/structure/same-component ordering or has duplicate/cyclic edges")
    audits = review.get("failure_audits")
    if not isinstance(audits, dict) or not set(audits) <= set(keys):
        raise ValueError("failure audits must bind known task keys")
    for key, audit in audits.items():
        if (not isinstance(audit, dict) or audit.get("write_call_settled") is not True
                or audit.get("write_outcome_audited") is not True
                or audit.get("additional_write_performed") is not False
                or not isinstance(audit.get("failure_sha256"), str)):
            raise ValueError("failure isolation requires a settled non-writing outcome audit")
        evidence(audit["evidence"])


def sealed_review(entry, state):
    review = json.loads(evidence(entry["review_file"]).read_text(encoding="utf-8"))
    if (entry.get("review_sha256") != digest(review) or review.get("task_digest") != task_digest(state)):
        raise ValueError("resume review seal or frozen task set changed")
    authorization(review, state)
    checkpoint = entry.get("progress_checkpoint", [])
    if len(checkpoint) != len(state["tasks"]):
        raise ValueError("resume review is missing the complete progress checkpoint")
    for prior, task in zip(checkpoint, state["tasks"]):
        history = prior.get("failure_history", [])
        if (prior.get("task_key") != task["task_key"] or task["attempts"] < prior["attempts"]
                or task.get("recovery_count", 0) < prior.get("recovery_count", 0)
                or task.get("failure_history", [])[:len(history)] != history):
            raise ValueError("resume cannot erase attempts, recovery count or failure history")
    for key, receipt in entry.get("done_receipts", {}).items():
        task = next((t for t in state["tasks"] if t["task_key"] == key), None)
        if task is None or task["status"] != "done" or digest(task) != receipt:
            raise ValueError("resume cannot mutate or replay a previously DONE receipt")
    return review


def validate_state(state):
    for entry in state.get("dependency_reviews", []):
        validate_graph(sealed_review(entry, state), state)
    for task in state["tasks"]:
        repair = task.get("transport_repair")
        if repair is None:
            continue
        review = sealed_review(repair, state)
        if (review.get("task_key") != task["task_key"] or review.get("schema") != "weekly-transport-repair.v1"
                or repair.get("approved_failure") not in task.get("failure_history", [])
                or task.get("recovery_count", 0) != repair.get("original_recovery_count")
                or type(repair.get("consumed")) is not bool
                or task["attempts"] != repair.get("original_attempts", -2) + int(repair["consumed"])
                or review.get("supported_binding") != {"kind": "pasteIndex", "control_id": "sheet-context-menu-paste"}):
            raise ValueError("transport repair seal, attempts, or original recovery history changed")
        if task["status"] in {"outstanding", "pending"} and review.get("code_hashes") != code_hashes():
            raise ValueError("transport repair requires the exact reviewed installed code hashes")


def select_index(state):
    """Never return None until every task, not merely runnable tasks, is DONE."""
    active = [(i, t) for i, t in enumerate(state["tasks"]) if t["status"] != "done"]
    if not active:
        return None
    unknown = [(i, t) for i, t in active if t["status"] not in {"outstanding", "failed"}]
    if unknown:
        return unknown[0][0]
    if not state.get("dependency_reviews"):
        return active[0][0]
    review = sealed_review(state["dependency_reviews"][-1], state)
    graph = review["depends_on"]
    by_key = {t["task_key"]: t for t in state["tasks"]}
    for i, task in active:
        if task["status"] == "failed":
            audit = review["failure_audits"].get(task["task_key"], {})
            if audit.get("failure_sha256") != digest(task.get("failure")):
                return i  # Newly failed or unaudited work remains a global stop.
    ready = [(i, t) for i, t in active if t["status"] == "outstanding"
             and all(by_key[k]["status"] == "done" for k in graph[t["task_key"]])]
    for i, task in ready:
        if "transport_repair" in task and not task["transport_repair"]["consumed"]:
            return i
    return ready[0][0] if ready else active[0][0]


def paste_control(intent, value):
    required = {"control_id", "role", "text", "index", "unique_count", "rect", "task_key",
                "observed_scope", "target_table_id", "target_range", "evidence_ref"}
    if not isinstance(value, dict) or set(value) != required:
        raise ValueError("fresh Paste control requires its exact identity/selection evidence fields")
    if (value["control_id"] != "sheet-context-menu-paste" or value["role"] != "menuitem"
            or value["text"].replace(" ", "") not in {"粘贴⌘+V", "Paste⌘+V"}
            or type(value["index"]) is not int or value["index"] < 0
            or type(value["unique_count"]) is not int or value["unique_count"] != 1
            or value["task_key"] != intent["task_key"] or value["observed_scope"] != intent["scope"]
            or value["target_table_id"] != (intent.get("target_table_id") or intent.get("target_sheet") or intent["scope"].get("sheet"))
            or value["target_range"] != intent.get("target_range")
            or not isinstance(value["evidence_ref"], str) or not value["evidence_ref"].strip()):
        raise ValueError("Paste identity, unique menu, scope, table or selection mismatch")
    rect = value["rect"]
    if (not isinstance(rect, dict) or set(rect) != {"x", "y", "width", "height"}
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in rect.values())
            or rect["width"] <= 0 or rect["height"] <= 0):
        raise ValueError("Paste control requires a real visible bounding rectangle")


def validate_transport(review, task, effective):
    audit = review.get("unchanged_audit", {})
    if (task["status"] != "failed" or task.get("recovery_count", 0) < 1 or "transport_repair" in task
            or task["intent"]["recipe_id"] != "sheet_values_v1"
            or review.get("task_key") != task["task_key"]
            or review.get("failure_sha256") != digest(task.get("failure"))
            or review.get("code_hashes") != code_hashes()
            or review.get("supported_binding") != {"kind": "pasteIndex", "control_id": "sheet-context-menu-paste"}):
        raise ValueError("transport repair needs one exhausted failed sheet task, latest failure and installed fix")
    if (audit.get("write_call_settled") is not True or audit.get("write_outcome_audited") is not True
            or audit.get("additional_write_performed") is not False
            or audit.get("observed_scope") != effective["scope"]
            or audit.get("target_table_id") != effective.get("target_table_id")
            or audit.get("target_range") != effective.get("target_range")
            or not isinstance(audit.get("original_values"), list) or not audit["original_values"]
            or audit.get("observed_values") != audit["original_values"]):
        raise ValueError("transport repair requires exact same-target unchanged original-value audit")
    evidence(audit["original_evidence"])
    evidence(audit["current_evidence"])
    evidence(review["binding_evidence"])
    qa = json.loads(evidence(review["qa_evidence"]).read_text(encoding="utf-8"))
    if qa.get("status") != "PASS_LOCAL_REPAIR_CANDIDATE" or qa.get("code_hashes") != review["code_hashes"]:
        raise ValueError("transport repair requires independent PASS tied to these installed code hashes")
