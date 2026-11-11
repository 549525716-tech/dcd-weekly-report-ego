#!/usr/bin/env python3
"""Small resumable local queue for frozen weekly-report write intents.

This is a local transaction ledger around check_write_intent.py.  It is not a
CUA interceptor and does not drive, observe, or prove any browser action.
"""
from __future__ import annotations

import argparse
import copy
import fcntl
import hashlib
import json
import os
import re
import sys
import tempfile
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from html.parser import HTMLParser
from typing import Any, Iterator

from check_write_intent import RECIPES, check
import weekly_resume_guards as resume


PLAN_SCHEMA = "weekly-batch.v1"
BOOTSTRAP_PLAN_SCHEMA = "weekly-batch-bootstrap.v1"
UPDATE_PLAN_SCHEMA = "weekly-update-batch.v1"
STATE_SCHEMA = "weekly-batch-state.v1"
BOUNDED_REPAIR_SCHEMA = "weekly-prose-bounded-repair.v1"
STYLE_REPAIR_SCHEMA = "weekly-prose-style-repair.v1"
SPAN_REFINEMENT_SCHEMA = "weekly-prose-span-refinement.v1"
STAGES = ("copy", "author", "sync")
PRE_OBSERVATION_KEYS = {
    "sheet_values_v1": {"task_key", "observed_scope", "clipboard_text", "observed_target_table_id", "observed_table_identity_ref"},
    "sheet_structure_v1": {"task_key", "observed_scope", "menu_closed_before_selection", "selected_row_interval", "menu_row_interval", "target_rows"},
    "sheet_format_v1": {"task_key", "observed_scope"},
    "prose_inline_v1": {"task_key", "observed_scope", "current_text", "selected_span_text", "selected_span_start", "selected_span_end"},
    "weekly_native_copy_v1": {"task_key", "observed_scope", "rich_feishu_record", "source_heading_start", "right_boundary_exclusion", "observed_toc_prefix", "target_heading_count"},
}
POST_OBSERVATION_KEYS = {
    "sheet_values_v1": {"task_key", "observed_scope", "observed_values", "observed_raw_values", "observed_native_total_rows", "observed_result_ref", "observed_target_table_id", "observed_table_identity_ref", "observed_formula_cells"},
    "sheet_structure_v1": {"task_key", "observed_scope", "observed_anchors", "observed_result_ref"},
    "sheet_format_v1": {"task_key", "observed_scope", "actual_application", "observed_styles", "name_box_selected", "selection_only", "observed_result_ref"},
    "prose_inline_v1": {"task_key", "observed_scope", "observed_text", "observed_inline_style_runs", "observed_result_ref"},
    "weekly_native_copy_v1": {"task_key", "observed_scope", "observed_result", "observed_result_ref", "observed_toc_prefix", "target_heading_count", "source_unchanged", "section_counts"},
}
FAILED_REOBSERVATION_KEYS = {
    "reobservation_of_failure_evidence", "write_call_settled",
    "write_outcome_audited", "reobservation_audit_ref",
    "additional_write_performed",
}
EXPECTED_REQUIRED = ("task_key", "recipe_id", "scope", "source_file", "expected_source_sha256")
SECTION_NAMES = ("一、车源", "二、商业化", "三、今年未推广商家运营规划", "四、后链路优秀商家案例分享")
SUPPORTED_COPY_SECTION_SETS = (
    frozenset(SECTION_NAMES),
    frozenset(("一、车源进度", "二、商业化进度", "三、独立付费专项", "四、后链路优秀商家案例分享")),
    frozenset(("一、车源进度", "二、商业化进度", "三、独立付费专项", "四、优秀商家案例")),
)
RECOVERY_REVIEW_KEYS = {
    "task_key", "cause_changed", "decision_ref", "audit_ref", "failed_route_key",
    "failure_evidence", "safe_state_ref", "write_call_settled", "write_outcome_audited",
}
REPAIR_OBSERVATION_KEYS = PRE_OBSERVATION_KEYS["prose_inline_v1"] | {
    "observed_inline_style_runs", "observed_result_ref",
}
UPDATE_OBSERVATION_KEYS = {"observed_target_identity", "target_identity_result_ref"}
DRAFT_OBSERVATION_KEYS = {"observed_draft_context", "draft_context_result_ref"}
APPEND_PRE_OBSERVATION_KEYS = {"task_key", "observed_scope", "observed_native_block_id",
    "observed_native_row_count", "observed_existing_values", "observed_add_control_block_id",
    "observed_add_rows_count", "add_rows_control_result_ref"}
APPEND_POST_OBSERVATION_KEYS = {"task_key", "observed_scope", "observed_native_block_id",
    "observed_native_row_count", "observed_existing_values", "observed_appended_values",
    "observed_anchors", "observed_result_ref"}
BINDING_OBSERVATION_KEYS = {"observed_binding", "binding_result_ref", "observed_locator", "locator_result_ref"}


class BatchError(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _json_file(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BatchError(f"{label} cannot be read as JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise BatchError(f"{label} must be a JSON object")
    return value


def _nonblank(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _scope_ok(scope: Any) -> bool:
    if not isinstance(scope, dict):
        return False
    url_form = all(k in scope for k in ("url", "week", "anchor"))
    sheet_form = all(k in scope for k in ("sheet", "range"))
    if url_form == sheet_form:
        return False
    keys = ("url", "week", "anchor") if url_form else ("sheet", "range")
    return all(_nonblank(scope.get(k)) for k in keys)


def _validate_task_list(plan: dict[str, Any], plan_path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    if not _nonblank(plan.get("run_id")):
        raise BatchError("run_id must be a nonblank string")
    tasks = plan.get("tasks")
    required = plan.get("required_task_keys")
    if not isinstance(tasks, list) or not tasks:
        raise BatchError("tasks must be a non-empty list")
    if not isinstance(required, list) or not required or not all(_nonblank(k) for k in required):
        raise BatchError("required_task_keys must be a non-empty list of strings")
    keys: list[str] = []
    result: list[dict[str, Any]] = []
    source_hashes: dict[str, str] = {}
    for index, task in enumerate(tasks):
        if not isinstance(task, dict):
            raise BatchError(f"task {index} must be an object")
        for name in ("task_key", "stage", "route_key", "intent"):
            if name not in task:
                raise BatchError(f"task {index} missing {name}")
        key = task["task_key"]
        if not _nonblank(key) or key in keys:
            raise BatchError("task keys must be unique nonblank strings")
        if task["stage"] not in STAGES:
            raise BatchError(f"task {key} has unknown stage")
        if not _nonblank(task["route_key"]):
            raise BatchError(f"task {key} route_key must be nonblank")
        intent = task["intent"]
        if not isinstance(intent, dict):
            raise BatchError(f"task {key} intent must be an object")
        bad_keys: list[str] = []
        def scan_frozen(value: Any) -> None:
            if isinstance(value, dict):
                for name, child in value.items():
                    if name == "phase" or name.startswith("observed"):
                        bad_keys.append(name)
                    scan_frozen(child)
            elif isinstance(value, list):
                for child in value:
                    scan_frozen(child)
        scan_frozen(intent)
        if bad_keys:
            raise BatchError(f"task {key} plan intent cannot contain phase/observed fields: {bad_keys[0]}")
        for name in EXPECTED_REQUIRED:
            if name not in intent:
                raise BatchError(f"task {key} intent missing {name}")
        if intent["task_key"] != key:
            raise BatchError(f"task {key} intent.task_key must equal task_key")
        if intent["recipe_id"] not in RECIPES:
            raise BatchError(f"task {key} has unknown recipe_id")
        if (intent["recipe_id"] == "sheet_structure_v1"
                and (intent.get("operation") == "append_rows" or intent.get("structure_transport") == "bottom_add_rows")
                and plan.get("mode") != "existing_draft"):
            raise BatchError("bottom_add_rows is limited to the existing_draft mode; legacy structural routes remain unchanged")
        if not _scope_ok(intent["scope"]):
            raise BatchError(f"task {key} intent.scope is invalid")
        source = Path(intent["source_file"])
        if not source.is_absolute():
            source = (plan_path.parent / source).resolve()
        else:
            source = source.resolve()
        if not source.is_file():
            raise BatchError(f"task {key} source_file does not exist or is not a regular file")
        expected_hash = intent["expected_source_sha256"]
        if not isinstance(expected_hash, str) or len(expected_hash) != 64:
            raise BatchError(f"task {key} expected_source_sha256 must be a SHA-256")
        try:
            source_key = str(source)
            if source_key not in source_hashes:
                source_hashes[source_key] = _sha256(source)
            actual_hash = source_hashes[source_key]
        except OSError as exc:
            raise BatchError(f"task {key} source hash cannot be read: {exc}") from exc
        if actual_hash.lower() != expected_hash.lower():
            raise BatchError(f"task {key} source_file SHA-256 differs from expected_source_sha256")
        frozen_intent = copy.deepcopy(intent)
        frozen_intent["source_file"] = str(source)
        if task["stage"] == "copy":
            _validate_copy_expectations(key, frozen_intent)
        result.append({"task_key": key, "stage": task["stage"], "route_key": task["route_key"], "intent": frozen_intent})
        keys.append(key)
    if required != keys:
        raise BatchError("required_task_keys must exactly equal ordered task keys")
    _validate_canonical_consumers(result)
    return result, keys


def _validate_canonical_consumers(tasks, *, final=False):
    """Enforce all canonical consumers at initialization and before final QA."""
    from commercial_reporting import validate_commercial_manifest
    from weekly_business_contract import validate_business_manifest, validate_tag_manifest, guard_protected_targets
    by_source = {}
    for task in tasks:
        by_source.setdefault(task["intent"]["source_file"], []).append(task)
    for source, source_tasks in by_source.items():
        try:
            document = json.loads(Path(source).read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            continue  # Non-JSON sources remain owned by existing source guards.
        if not isinstance(document, dict):
            continue
        try:
            validate_tag_manifest(document)
        except (ValueError, KeyError, TypeError) as exc:
            raise BatchError(f"merchant tag archive/binding: {exc}") from exc
        observations = {task["task_key"]: _canonical_binding_observation(task, task.get("postcheck_observation")) for task in source_tasks} if final else None
        if "weekly_business_contract" in document:
            try:
                guard_protected_targets(document["weekly_business_contract"], [task["intent"] for task in tasks])
                validate_business_manifest(document, tasks=[task["intent"] for task in source_tasks], observations=observations)
            except (ValueError, KeyError, TypeError, IndexError) as exc:
                raise BatchError(f"weekly business contract: {exc}") from exc
        override = document.get("source_scope_override", {})
        requested = ("commercial_reporting" in document or "canonical_reporting_policy" in document
            or isinstance(override, dict) and override.get("c2_revenue_policy") == "raw_source_preserved_reporting_total_unified")
        if not requested:
            continue
        try:
            validate_commercial_manifest(document, tasks=[task["intent"] for task in source_tasks], observations=observations)
        except ValueError as exc:
            raise BatchError(str(exc)) from exc


def _validate_plan(plan: dict[str, Any], plan_path: Path) -> tuple[list[dict[str, Any]], list[str]]:
    if plan.get("schema") != PLAN_SCHEMA:
        raise BatchError(f"schema must be {PLAN_SCHEMA}")
    result, keys = _validate_task_list(plan, plan_path)
    stages = [task["stage"] for task in result]
    if stages.count("copy") != 1:
        raise BatchError("plan must contain exactly one copy task")
    if "author" not in stages:
        raise BatchError("plan must contain at least one author task")
    stage_order = {"copy": 0, "author": 1, "sync": 2}
    if any(stage_order[stages[i]] > stage_order[stages[i + 1]] for i in range(len(stages) - 1)):
        raise BatchError("tasks must be ordered copy then author then optional sync")
    if stages[0] != "copy" or any(stage == "sync" for stage in stages[: stages.index("author")]):
        raise BatchError("tasks must be ordered copy then author then optional sync")
    identity = _validate_run_identity(plan.get("run_identity"), result[0], plan.get("replay"))
    _validate_profile_refresh(result, identity, "full_week")
    _validate_staged_task_bindings(result, identity)
    return result, keys


def _validate_run_identity(identity: Any, copy_task: dict[str, Any], replay: Any = None) -> dict[str, str]:
    required = {"owner", "report_url", "source_period", "target_period", "source_cutoff", "target_cutoff"}
    if not isinstance(identity, dict) or set(identity) != required:
        raise BatchError("run_identity must contain exactly owner, report_url, source_period, target_period, source_cutoff, and target_cutoff")
    if not all(_nonblank(identity.get(key)) for key in required):
        raise BatchError("run_identity fields must be nonblank strings")
    try:
        source_cutoff = date.fromisoformat(identity["source_cutoff"])
        target_cutoff = date.fromisoformat(identity["target_cutoff"])
    except ValueError as exc:
        raise BatchError("run_identity cutoffs must be ISO dates (YYYY-MM-DD)") from exc
    if identity["source_cutoff"] != source_cutoff.isoformat() or identity["target_cutoff"] != target_cutoff.isoformat():
        raise BatchError("run_identity cutoffs must use canonical YYYY-MM-DD format")
    if replay is not None:
        if (not isinstance(replay, dict) or set(replay) != {"mode", "authorization_ref"}
                or replay.get("mode") != "same_data" or not _nonblank(replay.get("authorization_ref"))):
            raise BatchError("replay requires exactly mode=same_data and a nonblank authorization_ref")
        if source_cutoff != target_cutoff:
            raise BatchError("same_data replay requires identical source_cutoff and target_cutoff")
        if identity["source_period"] == identity["target_period"]:
            raise BatchError("same_data replay requires distinct source_period and target_period")
    elif source_cutoff >= target_cutoff:
        raise BatchError("run_identity.source_cutoff must be earlier than target_cutoff")
    scope = copy_task["intent"]["scope"]
    toc = copy_task["intent"]["expected_toc_prefix"]
    if identity["report_url"] != scope.get("url"):
        raise BatchError("run_identity.report_url must equal copy scope.url")
    if identity["target_period"] != scope.get("week") or identity["target_period"] != toc[0]:
        raise BatchError("run_identity.target_period must equal copy scope.week and target TOC heading")
    if identity["source_period"] != toc[1]:
        raise BatchError("run_identity.source_period must equal copy source TOC heading")
    return copy.deepcopy(identity)


def _validate_bootstrap_plan(plan: dict[str, Any], plan_path: Path) -> tuple[list[dict[str, Any]], list[str], dict[str, str]]:
    if plan.get("schema") != BOOTSTRAP_PLAN_SCHEMA:
        raise BatchError(f"schema must be {BOOTSTRAP_PLAN_SCHEMA}")
    tasks, keys = _validate_task_list(plan, plan_path)
    if len(tasks) != 1 or tasks[0]["stage"] != "copy":
        raise BatchError("bootstrap plan must contain exactly one copy task")
    identity = _validate_run_identity(plan.get("run_identity"), tasks[0], plan.get("replay"))
    return tasks, keys, identity


def _validate_draft_preflight(reference, identity, tasks=None):
    """Validate a hash-bound, actual existing-draft observation, never a copy receipt.

    These are evidence consistency checks, not proof that an operator observed
    the UI honestly. Independent saved/readback QA still owns that judgment.
    """
    if not isinstance(reference, dict) or set(reference) != {"evidence_file", "expected_sha256"}:
        raise BatchError("existing_draft requires exact draft_preflight file/hash fields")
    path = Path(reference.get("evidence_file", ""))
    expected_hash = reference.get("expected_sha256")
    if (not path.is_absolute() or not path.is_file() or not isinstance(expected_hash, str)
            or not re.fullmatch(r"[0-9a-f]{64}", expected_hash) or _sha256(path) != expected_hash):
        raise BatchError("existing_draft preflight must be an existing absolute evidence file with exact SHA-256")
    evidence = _json_file(path, "existing draft preflight")
    keys = {"schema", "run_identity", "template_id", "observation_ref", "observed_target_heading_count",
            "observed_toc_prefix", "target_heading_block_id", "history_heading_block_id", "section_counts",
            "source_observation_refs", "editable_targets", "protected_snapshot"}
    if set(evidence) not in (keys, keys | {"source_backed_fields"}) or evidence.get("schema") != "weekly-existing-draft-preflight.v1":
        raise BatchError("existing_draft evidence has missing or unexpected fields")
    refreshed = evidence.get("source_backed_fields", [])
    if not isinstance(refreshed, list) or len(set(refreshed)) != len(refreshed) or set(refreshed) - {"daily_vehicle", "independent_paid"}:
        raise BatchError("existing_draft source_backed_fields must identify exact refreshed areas")
    if evidence["run_identity"] != identity or evidence["template_id"] != "weekly-2026-10-v2":
        raise BatchError("existing_draft evidence must bind current identity and V2 template")
    cutoff = date.fromisoformat(identity["target_cutoff"])
    period_key = f"{cutoff.year:04d}-{cutoff.month:02d}-W{(cutoff.day - 1) // 7 + 1}"
    if identity["target_period"] != period_key:
        raise BatchError("existing_draft target_period must be the canonical cutoff-derived YYYY-MM-Wn key")
    toc = evidence["observed_toc_prefix"]
    if (type(evidence["observed_target_heading_count"]) is not int or evidence["observed_target_heading_count"] != 1
            or not isinstance(toc, list) or len(toc) < 2 or not all(_nonblank(v) for v in toc)
            or not _draft_heading_matches(toc[0], identity["target_period"]) or len(set(toc)) != len(toc)
            or any(_draft_heading_matches(v, identity["target_period"]) for v in toc[1:])):
        raise BatchError("existing_draft requires exactly one actual current heading and distinct current/history boundary")
    for key in ("observation_ref", "target_heading_block_id", "history_heading_block_id"):
        if not _observed_ref(evidence[key]):
            raise BatchError(f"existing_draft requires actual {key}")
    if evidence["target_heading_block_id"] == evidence["history_heading_block_id"]:
        raise BatchError("existing_draft target and history block identities must differ")
    counts = evidence["section_counts"]
    if (not isinstance(counts, dict) or len(counts) != 4
            or not {"一、车源进度", "二、商业化进度", "三、独立付费专项"}.issubset(counts)
            or not set(counts) & {"四、后链路优秀商家案例分享", "四、优秀商家案例"}
            or any(type(v) is not int or v != 1 for v in counts.values())):
        raise BatchError("existing_draft requires all four actual V2 sections exactly once")
    refs = evidence["source_observation_refs"]
    if not isinstance(refs, list) or not refs or not all(_observed_ref(v) for v in refs):
        raise BatchError("existing_draft requires actual source observation references")
    protected = evidence["protected_snapshot"]
    protected_keys = {"user_month_targets", "post_link_section"}
    protected_keys.update(name for field, name in (("daily_vehicle", "vehicle_daily_average"), ("independent_paid", "independent_paid_section")) if field not in refreshed)
    if (not isinstance(protected, dict) or set(protected) != protected_keys
            or any(not isinstance(v, (dict, list, str)) for v in protected.values())):
        raise BatchError("existing_draft requires actual preserved target/deferred-section snapshots")
    targets = evidence["editable_targets"]
    target_keys = {"task_key", "anchor", "section_index", "block_id", "observation_ref", "range"}
    if not isinstance(targets, list) or not targets:
        raise BatchError("existing_draft requires observed editable targets")
    for target in targets:
        if (not isinstance(target, dict) or set(target) != target_keys
                or type(target["section_index"]) is not int or target["section_index"] not in ((0, 1, 2, 3) if "independent_paid" in refreshed else (0, 1, 2))
                or any(not _observed_ref(target[k]) for k in ("task_key", "anchor", "block_id", "observation_ref"))
                or target["block_id"] == evidence["history_heading_block_id"]
                or (target["section_index"] == 0) != (target["block_id"] == evidence["target_heading_block_id"])
                or (target["range"] is not None and not _nonblank(target["range"]))):
            raise BatchError("existing_draft editable targets must be actual section 1/2 blocks, never headings/history/deferred sections")
    if len({t["task_key"] for t in targets}) != len(targets):
        raise BatchError("existing_draft editable task keys must be unique")
    if tasks is not None:
        if [t["task_key"] for t in targets] != [t["task_key"] for t in tasks]:
            raise BatchError("existing_draft observed editable target list must equal ordered frozen tasks")
        for index, (target, task) in enumerate(zip(targets, tasks)):
            intent = task["intent"]
            if target["section_index"] == 3:
                document = _json_file(Path(intent["source_file"]), "independent paid frozen source")
                contract = document.get("weekly_business_contract", {})
                if not any(slot.get("task_key") == task["task_key"] and str(slot.get("metric", "")).startswith("independent_paid.") for slot in contract.get("slots", [])):
                    raise BatchError("section 3 edit requires its source-backed independent paid slot")
            if target["anchor"] != intent["scope"]["anchor"] or target["range"] != intent.get("target_range"):
                raise BatchError("existing_draft editable anchor/range differs from frozen task")
            if target["section_index"] == 0:
                if (index != 0 or intent["recipe_id"] != "prose_inline_v1"
                        or intent.get("expected_old_text") != toc[0]
                        or not _draft_heading_matches(intent.get("expected_text"), identity["target_period"])):
                    raise BatchError("existing_draft heading update must be the first prose task from actual old heading to same-period final heading")
    return evidence


def _draft_heading_matches(heading, period):
    if not isinstance(heading, str):
        return False
    match = re.fullmatch(r"(\d{4})-(\d{2})-W([1-5])", period)
    if not match:
        return False
    return heading == period or bool(re.match(rf"^{int(match[2])}月W{match[3]}(?:[-－—\s:：]|$)", heading))


def _draft_context(evidence, heading=None):
    context = {key: copy.deepcopy(evidence[key]) for key in
            ("template_id", "observed_target_heading_count", "target_heading_block_id", "history_heading_block_id")}
    context["observed_target_heading"] = heading if heading is not None else evidence["observed_toc_prefix"][0]
    context["observed_history_heading"] = evidence["observed_toc_prefix"][1]
    return context


def _validate_update_plan(plan: dict[str, Any], plan_path: Path) -> tuple[list[dict[str, Any]], list[str], dict[str, str]]:
    """Freeze only current authorized points; never invent a copy checkpoint."""
    if plan.get("schema") != UPDATE_PLAN_SCHEMA:
        raise BatchError(f"schema must be {UPDATE_PLAN_SCHEMA}")
    mode = plan.get("mode")
    if mode not in {"amendment", "sheet_update", "existing_draft"}:
        raise BatchError("update mode must be amendment, sheet_update or existing_draft")
    required = {"schema", "mode", "run_id", "run_identity", "authorization_ref", "required_task_keys", "tasks"}
    if mode == "amendment":
        required.add("prior_acceptance_ref")
    if mode == "existing_draft":
        required.add("draft_preflight")
        if "parent_completion" in plan:
            required.add("parent_completion")
    if set(plan) != required or not _nonblank(plan.get("authorization_ref")):
        raise BatchError("update plan requires exact fields and a current authorization_ref")
    if mode == "amendment" and not _nonblank(plan.get("prior_acceptance_ref")):
        raise BatchError("amendment requires a prior_acceptance_ref for the accepted current period")
    identity = plan.get("run_identity")
    identity_keys = {"owner", "report_url", "target_period", "target_cutoff", "scope_revision"}
    if (not isinstance(identity, dict) or set(identity) != identity_keys
            or not all(_nonblank(identity.get(key)) for key in identity_keys)):
        raise BatchError("update run_identity requires owner, report_url, target_period, target_cutoff, scope_revision")
    try:
        cutoff = date.fromisoformat(identity["target_cutoff"])
    except ValueError as exc:
        raise BatchError("update target_cutoff must be a canonical ISO date") from exc
    if cutoff.isoformat() != identity["target_cutoff"]:
        raise BatchError("update target_cutoff must be a canonical ISO date")
    tasks, keys = _validate_task_list(plan, plan_path)
    parent_fields = ()
    if "parent_completion" in plan:
        from weekly_parent_completion import validate_parent_completion
        parent_fields = validate_parent_completion(plan, tasks, identity, batch=sys.modules[__name__])
    _validate_profile_refresh(tasks, identity, mode, completed_parent_fields=parent_fields)
    draft = _validate_draft_preflight(plan["draft_preflight"], identity, tasks) if mode == "existing_draft" else None
    draft_heading = draft["observed_toc_prefix"][0] if draft else None
    seen_sync = False
    for task_index, (raw, task) in enumerate(zip(plan["tasks"], tasks)):
        if set(raw) != {"task_key", "stage", "route_key", "intent", "verified_target"}:
            raise BatchError("update tasks require exactly task_key, stage, route_key, intent, verified_target")
        intent = task["intent"]
        recipe = intent["recipe_id"]
        allowed_recipes = {"prose_inline_v1", "sheet_values_v1"}
        if draft is not None:
            allowed_recipes.add("sheet_structure_v1")
            if task["stage"] != "author":
                raise BatchError("existing_draft is author-only; preserve accepted support work, never copy/sync")
            if recipe == "sheet_structure_v1":
                rows = intent.get("target_rows")
                rectangle = re.fullmatch(r"[A-Z]+([1-9][0-9]*):[A-Z]+([1-9][0-9]*)", str(intent.get("target_range", "")))
                if (intent.get("operation") not in {"delete_surplus_rows", "append_rows"} or not isinstance(rows, list) or len(rows) != 2
                        or any(type(v) is not int for v in rows) or rows[0] <= 1 or rows[1] < rows[0]
                        or rectangle is None or [int(rectangle[1]), int(rectangle[2])] != rows
                        or not isinstance(intent.get("expected_anchors"), dict)):
                    raise BatchError("existing_draft structure permits only frozen bottom append or surplus-row deletion below header, with exact range and final anchors")
                if intent.get("operation") == "append_rows":
                    before, after, count = (intent.get(k) for k in ("native_rows_before", "native_rows_after", "rows_to_add"))
                    values = intent.get("expected_existing_values")
                    if (intent.get("structure_transport") != "bottom_add_rows"
                            or any(type(v) is not int for v in (before, after, count))
                            or before < 1 or count <= 0 or after != before + count or rows != [before + 1, after]
                            or intent.get("expected_native_block_id") != draft["editable_targets"][task_index]["block_id"]
                            or not isinstance(values, list) or len(values) != before):
                        raise BatchError("existing_draft append requires exact frozen bottom count, native block and original-row snapshot")
        if task["stage"] == "copy" or recipe not in allowed_recipes:
            raise BatchError("bounded updates allow prose/value replacement only, never copy or sheet creation/structure")
        if task["stage"] == "sync":
            seen_sync = True
            if recipe != "sheet_values_v1":
                raise BatchError("update sync tasks support existing sheet values only")
            if _validate_sync_owner_binding(intent)["owner"] != identity["owner"]:
                raise BatchError("update sync owner differs from run_identity.owner")
        elif seen_sync or mode == "sheet_update":
            raise BatchError("sheet_update is sync-only; amendment tasks must be author then sync")
        scope = intent["scope"]
        if set(scope) != {"url", "week", "anchor"} or scope["week"] != identity["target_period"]:
            raise BatchError("update scope requires exact URL/week/anchor in the current target period")
        if (task["stage"] == "author" or mode == "sheet_update") and scope["url"] != identity["report_url"]:
            raise BatchError("update target URL differs from the authorized primary document")
        target = raw["verified_target"]
        target_keys = {"scope", "owner", "period", "scope_revision", "existing_target", "preflight_ref"}
        if recipe == "sheet_values_v1" or (draft is not None and recipe == "sheet_structure_v1"):
            target_keys.update({"sheet", "range"})
        if not isinstance(target, dict) or set(target) != target_keys:
            raise BatchError("update verified_target must contain exact grounded target fields")
        if (target["scope"] != scope or target["owner"] != identity["owner"]
                or target["period"] != identity["target_period"]
                or target["scope_revision"] != identity["scope_revision"]
                or target["existing_target"] is not True or not _observed_ref(target["preflight_ref"])):
            raise BatchError("update verified_target must bind the current existing scope, owner, period, revision and actual preflight")
        if (recipe == "sheet_values_v1" or (draft is not None and recipe == "sheet_structure_v1")) and (
                not _nonblank(target["sheet"]) or not _nonblank(target["range"])
                or intent.get("target_sheet") != target["sheet"]
                or intent.get("target_range") != target["range"]):
            raise BatchError("update sheet/range must match frozen target_sheet/target_range")
        # Every update source is an owner/date-qualified manifest, including
        # prose patches. Recognized workbook manifests retain their inner hash.
        source = _json_file(Path(intent["source_file"]), "update source manifest")
        if source.get("owner") != identity["owner"] or source.get("cutoff") != identity["target_cutoff"]:
            raise BatchError("update source manifest owner/cutoff differs from current run_identity")
        _validate_known_source_identity(task, identity)
        task["verified_target"] = copy.deepcopy(target)
        if draft is not None:
            before = _draft_context(draft, draft_heading)
            if draft["editable_targets"][task_index]["section_index"] == 0:
                draft_heading = intent["expected_text"]
            task["draft_context"] = {"preflight": before, "postcheck": _draft_context(draft, draft_heading)}
    return tasks, keys, copy.deepcopy(identity)


def _validate_profile_refresh(tasks, identity, mode, *, completed_parent_fields=()):
    from weekly_business_contract import enforce_profile_refresh
    explicit_profile = os.environ.get("WEEKLY_EXECUTION_PROFILE")
    profile_path = Path(explicit_profile) if explicit_profile else Path.cwd() / "report-profile.json"
    if explicit_profile:
        expected_hash = os.environ.get("WEEKLY_EXECUTION_PROFILE_SHA256")
        if not profile_path.is_file() or hashlib.sha256(profile_path.read_bytes()).hexdigest() != expected_hash:
            raise BatchError("execution profile missing or changed from frozen binding")
    profile = _json_file(profile_path, "current report profile") if profile_path.is_file() else {}
    if profile.get("delivery", {}).get("mode") == "independent_copy":
        if (profile.get("copy_provenance", {}).get("authorized_copy_url") != identity.get("report_url")
                or profile.get("subject", {}).get("owner") != identity.get("owner")
                or profile.get("documents", {}).get("weekly_report", {}).get("url") != identity.get("report_url")):
            raise BatchError("team delivery requires the bound independent-copy execution profile; source profile cannot dispatch")
    contracts = []
    for source in {task["intent"]["source_file"] for task in tasks}:
        try:
            document = json.loads(Path(source).read_text(encoding="utf-8"))
        except (OSError, UnicodeError, json.JSONDecodeError):
            continue
        if isinstance(document, dict) and "weekly_business_contract" in document:
            contracts.append(document["weekly_business_contract"])
    try:
        enforce_profile_refresh(profile, mode=mode, identity=identity, contracts=contracts,
                                completed_parent_fields=completed_parent_fields)
    except (ValueError, TypeError, KeyError) as exc:
        raise BatchError(str(exc)) from exc


def _validate_sync_owner_binding(intent: dict[str, Any]) -> dict[str, str]:
    """Validate the frozen single-row owner binding without needing UI evidence."""
    import re
    expected = intent.get("owner_identity")
    if not isinstance(expected, dict) or set(expected) != {"owner", "cell"}:
        raise BatchError("sync requires frozen owner_identity with owner and cell")
    if not _nonblank(expected["owner"]):
        raise BatchError("sync owner_identity.owner must be nonblank")
    cell = re.fullmatch(r"[A-Za-z]+([1-9][0-9]*)", str(expected["cell"]))
    target = re.fullmatch(r"[A-Za-z]+([1-9][0-9]*)(?::[A-Za-z]+([1-9][0-9]*))?", str(intent.get("target_range", "")))
    if not cell or not target or not int(target[1]) == int(target[2] or target[1]) == int(cell[1]):
        raise BatchError("sync requires a single target row matching the owner identity cell")
    return copy.deepcopy(expected)


def _validate_known_source_identity(task: dict[str, Any], identity: dict[str, str]) -> None:
    """Bind only the comparison builder's documented manifest schema."""
    source_path = Path(task["intent"]["source_file"])
    if source_path.suffix.lower() != ".json":
        return
    try:
        source = json.loads(source_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError):
        return
    if not isinstance(source, dict) or source.get("schema") != "weekly-table-source.v1":
        return
    if source.get("owner") != identity["owner"]:
        raise BatchError(f"task {task['task_key']} weekly-table-source owner differs from run_identity.owner")
    if source.get("cutoff") != identity["target_cutoff"]:
        raise BatchError(f"task {task['task_key']} weekly-table-source cutoff differs from run_identity.target_cutoff")
    workbook_value = source.get("source_file")
    workbook_hash = source.get("source_sha256")
    if not _nonblank(workbook_value) or not isinstance(workbook_hash, str) or len(workbook_hash) != 64:
        raise BatchError(f"task {task['task_key']} weekly-table-source requires source_file and source_sha256")
    workbook_path = Path(workbook_value)
    if not workbook_path.is_absolute():
        workbook_path = (source_path.parent / workbook_path).resolve()
    else:
        workbook_path = workbook_path.resolve()
    if not workbook_path.is_file():
        raise BatchError(f"task {task['task_key']} weekly-table-source workbook does not exist")
    try:
        actual_workbook_hash = _sha256(workbook_path)
    except OSError as exc:
        raise BatchError(f"task {task['task_key']} weekly-table-source workbook hash cannot be read: {exc}") from exc
    if actual_workbook_hash.lower() != workbook_hash.lower():
        raise BatchError(f"task {task['task_key']} weekly-table-source workbook hash differs from source_sha256")


def _validate_staged_task_bindings(tasks: list[dict[str, Any]], identity: dict[str, str]) -> None:
    for task in tasks[1:]:
        intent = task["intent"]
        if task["stage"] == "author":
            scope = intent.get("scope")
            if not isinstance(scope, dict) or not all(_nonblank(scope.get(key)) for key in ("url", "week", "anchor")):
                raise BatchError(f"author task {task['task_key']} requires URL/week/anchor scope")
            if scope["url"] != identity["report_url"]:
                raise BatchError(f"author task {task['task_key']} scope.url differs from run_identity.report_url")
            if scope["week"] != identity["target_period"]:
                raise BatchError(f"author task {task['task_key']} scope.week differs from run_identity.target_period")
        elif task["stage"] == "sync":
            owner_identity = _validate_sync_owner_binding(intent)
            if owner_identity["owner"] != identity["owner"]:
                raise BatchError(f"sync task {task['task_key']} owner differs from run_identity.owner")
        _validate_known_source_identity(task, identity)


def _validate_copy_expectations(key: str, intent: dict[str, Any]) -> None:
    toc = intent.get("expected_toc_prefix")
    if not isinstance(toc, list) or len(toc) != 3 or not all(_nonblank(x) for x in toc):
        raise BatchError(f"copy task {key} requires expected_toc_prefix [target, source, nextHistory]")
    if "expected_section_counts" not in intent or "expected_target_heading_count" not in intent or "expected_source_unchanged" not in intent:
        raise BatchError(f"copy task {key} must freeze expected target count, source unchanged, and four section counts")
    counts = intent["expected_section_counts"]
    if (not isinstance(counts, dict)
            or frozenset(counts) not in SUPPORTED_COPY_SECTION_SETS
            or any(type(count) is not int or count != 1 for count in counts.values())):
        raise BatchError(f"copy task {key} expected_section_counts must freeze exactly one supported set of four sections at integer 1")
    if type(intent["expected_target_heading_count"]) is not int or intent["expected_target_heading_count"] != 1:
        raise BatchError(f"copy task {key} expected_target_heading_count must be integer 1")
    if intent["expected_source_unchanged"] is not True:
        raise BatchError(f"copy task {key} expected_source_unchanged must be true")


def _lock_path(state_path: Path) -> Path:
    return state_path.with_name(state_path.name + ".lock")


@contextmanager
def _operation_lock(state_path: Path) -> Iterator[None]:
    state_path.parent.mkdir(parents=True, exist_ok=True)
    with _lock_path(state_path).open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _atomic_save(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent), text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
        directory_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise


def _load_state(state_path: Path) -> dict[str, Any]:
    if not state_path.is_file():
        raise BatchError("state file does not exist")
    state = _json_file(state_path, "state")
    if state.get("schema") != STATE_SCHEMA:
        raise BatchError(f"state schema must be {STATE_SCHEMA}")
    return state


def _read_hashed_plan(path_value: Any, expected_hash: Any, label: str) -> tuple[Path, dict[str, Any]]:
    plan_path = Path(path_value or "")
    if not plan_path.is_file():
        raise BatchError(f"frozen {label} file does not exist")
    try:
        if _sha256(plan_path).lower() != str(expected_hash or "").lower():
            raise BatchError(f"{label} hash changed after seal")
    except OSError as exc:
        raise BatchError(f"{label} hash cannot be read: {exc}") from exc
    return plan_path, _json_file(plan_path, label)


def _validate_staged_integrity(state: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    bootstrap_path, bootstrap = _read_hashed_plan(
        state.get("plan_file"), state.get("plan_sha256"), "bootstrap plan"
    )
    bootstrap_tasks, bootstrap_keys, identity = _validate_bootstrap_plan(bootstrap, bootstrap_path)
    if (state.get("run_id") != bootstrap.get("run_id") or state.get("run_identity") != identity
            or state.get("replay") != bootstrap.get("replay")):
        raise BatchError("state run identity differs from frozen bootstrap plan")

    attached_file = state.get("attached_plan_file")
    if attached_file is None:
        tasks, keys = bootstrap_tasks, bootstrap_keys
        if state.get("attached_plan_sha256") is not None:
            raise BatchError("state has an attached plan hash without an attached plan")
    else:
        attached_path, attached = _read_hashed_plan(
            attached_file, state.get("attached_plan_sha256"), "attached plan"
        )
        tasks, keys = _validate_plan(attached, attached_path)
        if attached.get("run_id") != bootstrap.get("run_id"):
            raise BatchError("attached plan run_id differs from bootstrap run_id")
        attached_identity = _validate_run_identity(attached.get("run_identity"), tasks[0], attached.get("replay"))
        if attached_identity != identity:
            raise BatchError("attached plan run_identity differs from bootstrap run_identity")
        if attached.get("replay") != bootstrap.get("replay"):
            raise BatchError("attached plan replay authorization differs from bootstrap replay authorization")
        if tasks[0] != bootstrap_tasks[0]:
            raise BatchError("attached plan copy task differs from frozen bootstrap copy task")
        _validate_staged_task_bindings(tasks, identity)

    state_tasks = state.get("tasks")
    if not isinstance(state_tasks, list) or [task.get("task_key") for task in state_tasks] != keys:
        raise BatchError("state task keys differ from frozen staged plan")
    if state.get("required_task_keys") != keys:
        raise BatchError("state required task freeze differs from frozen staged plan")
    for expected, frozen in zip(tasks, state_tasks):
        if any(frozen.get(field) != expected[field] for field in ("task_key", "stage", "route_key", "intent")):
            raise BatchError(f"state frozen intent differs from staged plan for task {expected['task_key']}")
        if "bounded_repair" in frozen or "span_refinement" in frozen:
            effective_runtime_intent(frozen)
    return tasks, keys


def _validate_integrity(state: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    _validate_binding_chain(state)
    resume.validate_state(state)
    _validate_existing_reconciliations(state)
    if state.get("plan_variant") == "copy_bootstrap":
        return _validate_staged_integrity(state)
    if state.get("plan_variant") == "bounded_update":
        plan_path, plan = _read_hashed_plan(state.get("plan_file"), state.get("plan_sha256"), "update plan")
        tasks, keys, identity = _validate_update_plan(plan, plan_path)
        if (state.get("run_identity") != identity or state.get("run_id") != plan["run_id"]
                or state.get("required_task_keys") != keys
                or any(state.get(key) != plan.get(key) for key in ("mode", "authorization_ref", "prior_acceptance_ref", "draft_preflight", "parent_completion"))):
            raise BatchError("update state identity, authority or task freeze differs from sealed plan")
        stored = state.get("tasks")
        if not isinstance(stored, list) or len(stored) != len(tasks):
            raise BatchError("update state tasks differ from sealed plan")
        for expected, frozen in zip(tasks, stored):
            if not isinstance(frozen, dict) or any(frozen.get(key) != value for key, value in expected.items()):
                raise BatchError("update state frozen task or verified_target differs from sealed plan")
            if "bounded_repair" in frozen or "span_refinement" in frozen:
                effective_runtime_intent(frozen)
        return tasks, keys
    plan_path = Path(state.get("plan_file", ""))
    if not plan_path.is_file():
        raise BatchError("frozen plan file does not exist")
    try:
        if _sha256(plan_path).lower() != str(state.get("plan_sha256", "")).lower():
            raise BatchError("plan hash changed after init")
    except OSError as exc:
        raise BatchError(f"plan hash cannot be read: {exc}") from exc
    plan = _json_file(plan_path, "plan")
    tasks, keys = _validate_plan(plan, plan_path)
    identity = _validate_run_identity(plan.get("run_identity"), tasks[0], plan.get("replay"))
    state_tasks = state.get("tasks")
    if not isinstance(state_tasks, list) or [task.get("task_key") for task in state_tasks] != keys:
        raise BatchError("state task keys differ from frozen plan")
    if (state.get("required_task_keys") != keys or state.get("run_id") != plan.get("run_id")
            or state.get("run_identity") != identity or state.get("replay") != plan.get("replay")):
        raise BatchError("state required task freeze differs from frozen plan")
    for expected, frozen in zip(tasks, state_tasks):
        if any(frozen.get(field) != expected[field] for field in ("task_key", "stage", "route_key", "intent")):
            raise BatchError(f"state frozen intent differs from plan for task {expected['task_key']}")
        if "bounded_repair" in frozen or "span_refinement" in frozen:
            effective_runtime_intent(frozen)
    return tasks, keys


def _read_observation(path_value: str, label: str) -> dict[str, Any]:
    if path_value == "-":
        try:
            value = json.load(sys.stdin)
        except (json.JSONDecodeError, OSError) as exc:
            raise BatchError(f"{label} is not valid JSON: {exc}") from exc
        if not isinstance(value, dict):
            raise BatchError(f"{label} must be a JSON object")
        return value
    return _json_file(Path(path_value), label)


def _current_index(state: dict[str, Any]) -> int | None:
    return resume.select_index(state)


def _task_result(task: dict[str, Any]) -> dict[str, Any]:
    result = {"task_key": task["task_key"], "stage": task["stage"], "route_key": task["route_key"], "intent": copy.deepcopy(task["intent"])}
    if "verified_target" in task:
        result["verified_target"] = copy.deepcopy(task["verified_target"])
    if "transport_repair" in task:
        result["transport_repair"] = {"review_sha256": task["transport_repair"]["review_sha256"],
                                      "supported_binding": {"kind": "pasteIndex", "control_id": "sheet-context-menu-paste"}}
    if "draft_context" in task:
        result["draft_context"] = copy.deepcopy(task["draft_context"])
    if "runtime_locator" in task:
        result["runtime_locator"] = copy.deepcopy(task["runtime_locator"])
        result["runtime_binding"] = copy.deepcopy(task["runtime_binding"])
    if "bounded_repair" in task or "span_refinement" in task or "runtime_locator" in task:
        result["runtime_intent"] = effective_runtime_intent(task)
        result["bounded_repair"] = "bounded_repair" in task
        result["span_refinement"] = "span_refinement" in task
    return result


def _review_digest(review: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(review, ensure_ascii=False, sort_keys=True,
                                     separators=(",", ":")).encode("utf-8")).hexdigest()


class _BlockIdentityParser(HTMLParser):
    """Extract record identity from the saved HTML, never a newly guessed ID."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = None
        self.zones = []
        self.leaves = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if self.root is None:
            self.root = attrs
        if "data-zone-id" in attrs:
            self.zones.append(attrs["data-zone-id"])
        if attrs.get("data-string") == "true" and attrs.get("data-enter") != "true":
            self.leaves.append(attrs.get("style", ""))


def _dom_blocks(raw):
    if not isinstance(raw, list) or not raw:
        raise BatchError("binding DOM evidence must contain a nonempty block array")
    result, records, ids = [], set(), set()
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("html"), str) or not isinstance(item.get("text"), str):
            raise BatchError("binding DOM evidence needs actual html and text per block")
        parser = _BlockIdentityParser()
        parser.feed(item["html"])
        root = parser.root or {}
        record, block_id = root.get("data-record-id"), root.get("data-block-id")
        if (not _nonblank(record) or not re.fullmatch(r"[A-Za-z0-9_-]+", record)
                or not _nonblank(block_id) or str(item.get("id")) != block_id
                or (item.get("record") is not None and item["record"] != record)):
            raise BatchError("binding DOM root record/block IDs disagree or are missing")
        if record in records or block_id in ids:
            raise BatchError("binding DOM record/block identity is not one-to-one")
        records.add(record); ids.add(block_id)
        result.append({"record_id": record, "block_id": block_id,
                       "zone_id": block_id if block_id in parser.zones else None,
                       "type": root.get("data-block-type"),
                       "text": item["text"].replace("\u200b", ""), "leaf_styles": parser.leaves})
    return result


def _binding_file(descriptor, label):
    if (not isinstance(descriptor, dict) or set(descriptor) != {"path", "sha256"}
            or not _nonblank(descriptor.get("path")) or not Path(descriptor["path"]).is_absolute()
            or not Path(descriptor["path"]).is_file()
            or _sha256(Path(descriptor["path"])) != descriptor.get("sha256")):
        raise BatchError(f"{label} must bind an existing absolute evidence path and exact SHA-256")
    return json.loads(Path(descriptor["path"]).read_text(encoding="utf-8"))


def _original_task_digest(state):
    return _review_digest([{key: task[key] for key in ("task_key", "stage", "route_key", "intent")}
                           for task in state["tasks"]])


def _binding_progress_checkpoint(state):
    return [{"task_key": t["task_key"], "status": t["status"], "attempts": t["attempts"],
             "recovery_count": t.get("recovery_count", 0), "failure_history": copy.deepcopy(t.get("failure_history", []))}
            for t in state["tasks"]]


def _binding_projection(state, review):
    """Replay the reviewed derivation from hashed before/after evidence.

    This validates evidence consistency, not the truth of the operator's UI
    observation. The original copy receipt, not the new snapshot, anchors W3.
    """
    if isinstance(review, dict) and review.get("schema") == "weekly-binding-rebase.native-copy.v1":
        from weekly_native_resume import native_copy_projection
        return native_copy_projection(state, review)
    if state.get("mode") == "existing_draft":
        raise BatchError("existing_draft binding migration is unsupported; stop and audit, never fabricate a DONE copy")
    required = {"schema", "expected_state_sha256", "previous_transition_sha256", "decision_ref",
                "audit_ref", "baseline_target", "baseline_source", "baseline_provenance_ref",
                "fresh_snapshot", "from_binding", "to_binding", "settlement"}
    if not isinstance(review, dict) or set(review) != required or review["schema"] != "weekly-binding-rebase.v1":
        raise BatchError("binding rebase requires exact weekly-binding-rebase.v1 review fields")
    for key in ("expected_state_sha256", "decision_ref", "audit_ref", "baseline_provenance_ref"):
        if not _nonblank(review[key]):
            raise BatchError(f"binding rebase requires nonblank {key}")
    settlement = review["settlement"]
    booleans = {"write_call_settled": True, "write_outcome_audited": True,
                "additional_write_performed": False, "old_controller_quiesced": True,
                "ownership_conflict": False}
    if (not isinstance(settlement, dict) or set(settlement) != set(booleans) | {"evidence_ref"}
            or any(settlement.get(key) is not value for key, value in booleans.items())
            or not _observed_ref(settlement.get("evidence_ref"))):
        raise BatchError("rebind requires settled audited writes, quiesced old actor and conflict-free ownership")
    identity = state["run_identity"]
    copy_tasks = [t for t in state["tasks"] if t["stage"] == "copy"]
    if len(copy_tasks) != 1 or copy_tasks[0]["status"] != "done":
        raise BatchError("binding migration requires the original DONE copy checkpoint; no init/copy replay")
    copy_task = copy_tasks[0]
    target_path = review["baseline_target"].get("path")
    receipt = copy_task.get("postcheck_observation", {})
    if target_path != receipt.get("observed_result_ref"):
        raise BatchError("legacy baseline target must be the original saved copy receipt DOM, not a new observation")
    before = _dom_blocks(_binding_file(review["baseline_target"], "baseline target"))
    source = _dom_blocks(_binding_file(review["baseline_source"], "baseline source"))
    if (before[0]["type"] != "heading1" or before[0]["text"] != identity["target_period"]
            or source[0]["type"] != "heading1" or source[0]["text"] != identity["source_period"]
            or sum(x["type"] == "heading1" for x in before) != 1
            or sum(x["type"] == "heading1" for x in source) != 1
            or set(x["record_id"] for x in before) & set(x["record_id"] for x in source)):
        raise BatchError("baseline must contain separate complete target/source weeks with distinct stable records")
    # The archived native Copy payload was frozen before the current block was
    # created. It independently anchors source records; a new observation may
    # not nominate another historical week as the old baseline.
    copy_source = Path(copy_task["intent"]["source_file"])
    if _sha256(copy_source) != copy_task["intent"]["expected_source_sha256"]:
        raise BatchError("original native copy source hash changed")
    clipboard = json.loads(copy_source.read_text(encoding="utf-8"))
    native = [entry for item in clipboard if isinstance(item, dict) for entry in item.get("entries", [])
              if entry.get("mimeType") == "docx/record"] if isinstance(clipboard, list) else []
    if len(native) != 1:
        raise BatchError("legacy migration needs the original frozen native record payload as source identity proof")
    copied_records = json.loads(native[0]["text"])
    record_map = copied_records.get("recordMap", {})
    top_records = copied_records.get("recordIds", [])
    if (not top_records or source[0]["record_id"] != top_records[0]
            or any(x["record_id"] not in record_map for x in source)
            or [x["record_id"] for x in source if x["record_id"] in top_records] != top_records):
        raise BatchError("source baseline records/order do not match the original frozen native Copy")
    for block in source:
        frozen = record_map[block["record_id"]].get("snapshot", {})
        chunks = frozen.get("text", {}).get("initialAttributedTexts", {}).get("text", {})
        if chunks:
            text = "".join(chunks[key] for key in sorted(chunks, key=lambda k: int(k)))
            actual = block["text"]
            if actual not in (text, "•" + text) and re.sub(r"^\d+\.", "", actual) != text:
                raise BatchError("source baseline text does not match the original frozen native Copy")
    # Anchor every baseline volatile ID/text to the old durable copy result.
    copied = receipt.get("observed_result", {}).get("content_blocks", [])
    if [(str(x.get("id")), x.get("text", "").replace("\u200b", "")) for x in copied] != [
            (x["block_id"], x["text"]) for x in before]:
        raise BatchError("baseline target differs from the persisted copy result")
    snapshot = _binding_file(review["fresh_snapshot"], "fresh snapshot")
    snap_keys = {"schema", "document_url", "owner", "actor_id", "session_id", "tab_id",
                 "observed_at", "evidence_ref", "complete_document", "blocks"}
    binding = review["to_binding"]
    bind_keys = {"actor_id", "session_id", "tab_id", "document_url"}
    if (not isinstance(binding, dict) or set(binding) != bind_keys or not all(_nonblank(v) for v in binding.values())
            or binding["document_url"] != identity["report_url"]
            or not isinstance(snapshot, dict) or set(snapshot) != snap_keys
            or snapshot.get("schema") != "weekly-browser-snapshot.v1"
            or snapshot.get("complete_document") is not True
            or snapshot.get("owner") != identity["owner"]
            or any(snapshot.get(key) != value for key, value in binding.items())
            or not _observed_ref(snapshot.get("evidence_ref"))):
        raise BatchError("fresh binding snapshot must prove exact document, owner, actor, session, tab and complete boundaries")
    try:
        observed_at = datetime.fromisoformat(snapshot["observed_at"])
        if observed_at.tzinfo is None:
            raise ValueError()
    except (ValueError, TypeError):
        raise BatchError("binding snapshot observed_at must include timezone")
    after = _dom_blocks(snapshot["blocks"])
    targets = [i for i, x in enumerate(after) if x["type"] == "heading1" and x["text"] == identity["target_period"]]
    sources = [i for i, x in enumerate(after) if x["type"] == "heading1" and x["text"] == identity["source_period"]]
    if len(targets) != 1 or len(sources) != 1 or targets[0] >= sources[0]:
        raise BatchError("original target/source week missing, duplicated or reversed; rebind cannot create a week")
    start, stop = targets[0], sources[0]
    end = next((i for i in range(stop + 1, len(after)) if after[i]["type"] == "heading1"), len(after))
    current_target, current_source = after[start:stop], after[stop:end]
    if [x["record_id"] for x in before] != [x["record_id"] for x in current_target]:
        raise BatchError("target stable records/order changed; refusing duplicate or historical redirection")
    semantic = lambda rows: [{k: x[k] for k in ("record_id", "type", "text", "leaf_styles")} for x in rows]
    if semantic(source) != semantic(current_source):
        raise BatchError("source/history boundary content or stable identity changed")
    old_by_id = {x["block_id"]: x for x in before}
    current_by_record = {x["record_id"]: x for x in current_target}
    locators = {}
    for task in state["tasks"]:
        if task["stage"] == "copy":
            continue
        scope = task["intent"]["scope"]
        match = re.match(r"^(zone|data-block-id)=([^ |]+)(?= \|)", scope.get("anchor", ""))
        if (scope.get("url") != identity["report_url"] or scope.get("week") != identity["target_period"]
                or not match or match[2] not in old_by_id):
            raise BatchError("rebase supports only original report-block locators, not other owners/documents/ranges")
        old = old_by_id[match[2]]
        for key in ("expected_zone_id", "expected_native_block_id", "expected_block_id"):
            if key in task["intent"] and task["intent"][key] != old["block_id"]:
                raise BatchError("original volatile locator aliases disagree with frozen scope")
        current = current_by_record[old["record_id"]]
        if current["type"] != old["type"] or (match[1] == "zone" and current["zone_id"] is None):
            raise BatchError("record type/zone changed")
        new_scope = dict(scope, anchor=match[1] + "=" + current["block_id"] + scope["anchor"][match.end():])
        locators[task["task_key"]] = {
            "scope": new_scope, "record_id": old["record_id"], "block_id": current["block_id"],
            "zone_id": current["zone_id"], "target_record_id": before[0]["record_id"],
            "source_record_id": source[0]["record_id"], "document_url": identity["report_url"]}
    return locators, observed_at


def _validate_binding_chain(state):
    chain = state.get("binding_chain", [])
    if not isinstance(chain, list):
        raise BatchError("binding chain must be an array")
    previous, binding, locators = None, None, {}
    task_bindings = {}
    first_baseline = None
    for epoch, entry in enumerate(chain, 1):
        fields = {"epoch", "at", "review", "intent_sha256", "progress_checkpoint", "sha256"}
        if (not isinstance(entry, dict) or set(entry) not in (fields, fields | {"preserve_done_bindings"})
                or ("preserve_done_bindings" in entry and entry["preserve_done_bindings"] is not True)):
            raise BatchError("binding transition has invalid fields")
        sealed = {k: v for k, v in entry.items() if k != "sha256"}
        review = entry["review"]
        if (entry["epoch"] != epoch or entry["sha256"] != _review_digest(sealed)
                or entry["intent_sha256"] != _original_task_digest(state)
                or review.get("previous_transition_sha256") != previous or review.get("from_binding") != binding):
            raise BatchError("binding hash chain or immutable original intent seal is invalid")
        checkpoint = entry["progress_checkpoint"]
        if not isinstance(checkpoint, list) or len(checkpoint) != len(state["tasks"]):
            raise BatchError("binding progress checkpoint is invalid")
        for prior, task in zip(checkpoint, state["tasks"]):
            history = prior.get("failure_history", [])
            if (prior.get("task_key") != task["task_key"]
                    or (prior.get("status") == "done" and task["status"] != "done")
                    or task["attempts"] < prior.get("attempts", 0)
                    or task.get("recovery_count", 0) < prior.get("recovery_count", 0)
                    or task.get("failure_history", [])[:len(history)] != history):
                raise BatchError("binding transition cannot replay DONE tasks or erase attempts/failure history")
        baseline = [review.get("baseline_target"), review.get("baseline_source"), review.get("baseline_target_native")]
        if first_baseline is not None and baseline != first_baseline:
            raise BatchError("binding baseline cannot be replaced after migration")
        first_baseline = baseline
        projection_state = state
        if review.get("schema") == "weekly-binding-rebase.native-copy.v1":
            # Replay a sealed transition against its own checked progress, not
            # the task that happens to be current after later writes complete.
            # New rebinds still project the live state in Runtime.rebind; live
            # per-task observations retain their current binding/locator checks.
            projection_state = dict(state, tasks=[dict(task, status=prior["status"])
                                                 for prior, task in zip(checkpoint, state["tasks"])])
        projected, _ = _binding_projection(projection_state, review)
        binding = dict(review["to_binding"], epoch=epoch, transition_sha256=entry["sha256"])
        for prior in checkpoint:
            key = prior["task_key"]
            if key not in projected:
                continue
            # A finished receipt belongs to the epoch where it was observed.
            # New transitions retain that checked alias; old transition files
            # without this flag keep their original validation semantics.
            if entry.get("preserve_done_bindings") and prior["status"] == "done" and key in locators:
                continue
            locators[key] = projected[key]
            task_bindings[key] = binding
        previous = entry["sha256"]
    for task in state["tasks"]:
        expected = locators.get(task["task_key"])
        if expected is None:
            if "runtime_locator" in task or "runtime_binding" in task:
                raise BatchError("unsealed runtime locator or copy locator is forbidden")
        elif task.get("runtime_locator") != expected or task.get("runtime_binding") != task_bindings[task["task_key"]]:
            raise BatchError("runtime locator differs from sealed before/after evidence")
    return binding


def _apply_runtime_locator(task, intent):
    if "runtime_locator" in task:
        intent["scope"] = copy.deepcopy(task["runtime_locator"]["scope"])
        for key in ("expected_zone_id", "expected_native_block_id", "expected_block_id"):
            if key in intent:
                intent[key] = task["runtime_locator"]["zone_id" if key == "expected_zone_id" else "block_id"]
        if task["runtime_locator"].get("native_copy"):
            locator = task["runtime_locator"]
            if "target_table_id" in intent:
                intent["target_table_id"] = locator["block_id"]
            if "native_table_cell" in intent:
                intent["native_table_cell"]["zone_id"] = locator["zone_id"]
            if "ui_target_context" in intent:
                intent["ui_target_context"]["block_id"] = locator["block_id"]
                if "zone_id" in intent["ui_target_context"]:
                    intent["ui_target_context"]["zone_id"] = locator["zone_id"]
    return intent


def _canonical_binding_observation(task, observation):
    """Validate actual new locators, then project only identity aliases to frozen space.

    Original source payloads and actual persisted observations are never rewritten.
    Pre-rebind DONE receipts remain valid at their original frozen coordinates.
    """
    if not task.get("runtime_locator", {}).get("native_copy") or observation is None:
        return copy.deepcopy(observation)
    original = task["intent"]
    if observation.get("observed_scope") == original["scope"] and "observed_binding" not in observation:
        if task.get("status") != "done":
            raise BatchError("uncompleted rebound task cannot use an old unbound observation")
        return copy.deepcopy(observation)
    _check_binding_observation(task, observation)
    effective = effective_runtime_intent(task)
    if observation.get("observed_scope") != effective["scope"]:
        raise BatchError("rebound observation does not match the sealed current scope")
    result = copy.deepcopy(observation)
    result["observed_scope"] = copy.deepcopy(original["scope"])
    if "target_table_id" in original:
        if observation.get("observed_target_table_id") != effective["target_table_id"] or not _observed_ref(observation.get("observed_table_identity_ref")):
            raise BatchError("rebound actual table identity differs from sealed locator")
        result["observed_target_table_id"] = original["target_table_id"]
    if "native_table_cell" in original:
        actual = observation.get("observed_native_table_cell")
        cell = effective["native_table_cell"]
        keys = ("table_record", "cell_record", "cell_textblock_record", "zone_id", "row_index", "column_index")
        if not isinstance(actual, dict) or any(actual.get(k) != cell[k] for k in keys):
            raise BatchError("rebound native table/cell/textblock/zone identity differs from sealed locator")
        result["observed_native_table_cell"]["zone_id"] = original["native_table_cell"]["zone_id"]
        if "observed_cell_selection" in observation:
            selection = observation["observed_cell_selection"]
            for end in ("anchor", "focus"):
                point = selection.get(end, {}) if isinstance(selection, dict) else {}
                if any(point.get(k) != cell[k] for k in ("table_record", "cell_record", "cell_textblock_record", "zone_id")):
                    raise BatchError("rebound selection endpoints differ from sealed native cell/zone")
                result["observed_cell_selection"][end]["zone_id"] = original["native_table_cell"]["zone_id"]
    if "observed_native_block_id" in result and "expected_native_block_id" in original:
        if result["observed_native_block_id"] != effective["expected_native_block_id"]:
            raise BatchError("rebound native block identity differs from sealed locator")
        result["observed_native_block_id"] = original["expected_native_block_id"]
    return result


def _canonical_binding_intent(task, merged, phase):
    if not task.get("runtime_locator", {}).get("native_copy"):
        return merged
    observation = _canonical_binding_observation(task, merged)
    original = _content_runtime_intent(task, phase)
    for key in ("scope", "target_table_id", "expected_zone_id", "expected_native_block_id", "expected_block_id", "native_table_cell", "ui_target_context"):
        if key in original:
            observation[key] = copy.deepcopy(original[key])
    return observation


def _observed_ref(value: Any) -> bool:
    return (_nonblank(value) and "clipboard" not in value.lower()
            and not value.lower().startswith("paste:"))


def _style_cells(text: str, runs: Any) -> list[dict[str, Any]]:
    """Normalize complete, explicit, non-overlapping style evidence by offset."""
    if not isinstance(runs, list) or not runs:
        raise BatchError("bounded repair requires complete nonempty inline style runs")
    styles: list[Any] = [None] * len(text)
    for run in runs:
        if not isinstance(run, dict):
            raise BatchError("bounded repair style run must be an object")
        start, end = run.get("start"), run.get("end")
        attrs = {key: value for key, value in run.items() if key not in {"start", "end"}}
        if (type(start) is not int or type(end) is not int
                or not 0 <= start < end <= len(text) or not attrs):
            raise BatchError("bounded repair style runs require valid offsets and explicit attributes")
        for offset in range(start, end):
            if styles[offset] is not None:
                raise BatchError("bounded repair style runs cannot overlap")
            styles[offset] = attrs
    if any(style is None for style in styles):
        raise BatchError("bounded repair style runs must cover the complete paragraph")
    return styles


def _original_prose_span(task: dict[str, Any], preflight: Any) -> tuple[str, int, int]:
    intent = task["intent"]
    if not isinstance(preflight, dict):
        raise BatchError("bounded repair requires the original persisted preflight")
    old = intent.get("expected_old_text", intent.get("old_text"))
    selected = intent.get("expected_selected_span", intent.get("selected_span_text"))
    start = intent.get("selected_span_start", preflight.get("selected_span_start"))
    end = intent.get("selected_span_end", preflight.get("selected_span_end"))
    if (not isinstance(old, str) or not isinstance(selected, str) or not selected
            or preflight.get("current_text") != old
            or preflight.get("selected_span_text") != selected):
        raise BatchError("bounded repair original preflight must match the frozen prose preimage")
    if start is None and end is None and old.count(selected) == 1:
        start, end = old.index(selected), old.index(selected) + len(selected)
    if (type(start) is not int or type(end) is not int
            or not 0 <= start < end <= len(old) or old[start:end] != selected
            or (start == 0 and end == len(old))):
        raise BatchError("bounded repair requires one exact original span, not the whole paragraph")
    for key, expected in (("selected_span_start", start), ("selected_span_end", end)):
        if key in preflight and preflight[key] != expected:
            raise BatchError("bounded repair original offsets differ from persisted preflight")
    return old, start, end


def _recovery_observation(task: dict[str, Any], review: Any,
                          approved_failure: Any, schema: str) -> dict[str, Any]:
    intent = task["intent"]
    if task.get("stage") != "author" or intent.get("recipe_id") != "prose_inline_v1":
        raise BatchError("bounded repair supports author prose_inline_v1 only")
    required = RECOVERY_REVIEW_KEYS | {"schema", "safe_prose_observation"}
    if not isinstance(review, dict) or set(review) != required:
        raise BatchError("bounded repair review requires exactly its documented evidence fields")
    if review["schema"] != schema:
        raise BatchError(f"bounded repair review schema must be {schema}")
    for key in RECOVERY_REVIEW_KEYS - {"write_call_settled", "write_outcome_audited"}:
        if not _nonblank(review[key]):
            raise BatchError(f"bounded repair review requires nonblank {key}")
    if review["task_key"] != task["task_key"] or review["failed_route_key"] != task["route_key"]:
        raise BatchError("bounded repair review must bind the same task and failed route")
    if (not isinstance(approved_failure, dict)
            or review["failure_evidence"] != approved_failure.get("evidence")):
        raise BatchError("bounded repair review must bind the audited failure")
    if review["write_call_settled"] is not True or review["write_outcome_audited"] is not True:
        raise BatchError("bounded repair requires settled and audited write outcome")
    obs = review["safe_prose_observation"]
    repair_keys = REPAIR_OBSERVATION_KEYS | (UPDATE_OBSERVATION_KEYS if "verified_target" in task else set())
    if "runtime_locator" in task:
        repair_keys |= BINDING_OBSERVATION_KEYS
    if not isinstance(obs, dict) or set(obs) != repair_keys:
        raise BatchError("bounded repair requires exact current span, scope, style, and observation evidence")
    if obs["task_key"] != task["task_key"] or obs["observed_scope"] != _apply_runtime_locator(task, copy.deepcopy(intent))["scope"]:
        raise BatchError("bounded repair observation must bind the frozen task and scope")
    if not _observed_ref(obs["observed_result_ref"]):
        raise BatchError("bounded repair requires an actual non-clipboard observation reference")
    if "verified_target" in task:
        _check_update_target(task, obs)
    _check_binding_observation(task, obs)
    return obs


def _repair_runtime_intent(
    task: dict[str, Any], review: Any, original_preflight: Any,
    approved_failure: Any,
) -> dict[str, Any]:
    """Validate the reviewed changed preimage; never change the final contract."""
    intent = task["intent"]
    obs = _recovery_observation(task, review, approved_failure, BOUNDED_REPAIR_SCHEMA)
    old, start, end = _original_prose_span(task, original_preflight)
    prefix, suffix = old[:start], old[end:]
    current, span = obs["current_text"], obs["selected_span_text"]
    if (not isinstance(current, str) or not isinstance(span, str) or not span
            or current != prefix + span + suffix or current == old
            or type(obs["selected_span_start"]) is not int
            or type(obs["selected_span_end"]) is not int
            or obs["selected_span_start"] != start
            or obs["selected_span_end"] != start + len(span)):
        raise BatchError("bounded repair changed preimage must preserve the exact original prefix/suffix and span boundary")
    replacement = intent.get("replacement_text")
    final = intent.get("expected_text")
    if (not isinstance(replacement, str) or not replacement
            or final != prefix + replacement + suffix):
        raise BatchError("bounded repair replacement must produce the original frozen final text")
    if current == final:
        raise BatchError("bounded repair is unnecessary: use audited non-writing reobservation")
    final_styles = _style_cells(final, intent.get("expected_inline_style_runs"))
    span_styles = final_styles[start:start + len(replacement)]
    if any(style != span_styles[0] for style in span_styles):
        raise BatchError("bounded repair requires uniform frozen style inside the replaced span")
    current_styles = _style_cells(current, obs["observed_inline_style_runs"])
    expected_styles = final_styles[:start] + [span_styles[0]] * len(span) + final_styles[start + len(replacement):]
    if current_styles != expected_styles:
        raise BatchError("bounded repair current styles differ from the frozen final style contract")
    runtime = copy.deepcopy(intent)
    runtime.update(expected_old_text=current, expected_selected_span=span,
                   selected_span_text=span, selected_span_start=start,
                   selected_span_end=start + len(span))
    # Honor legacy aliases without letting one retain an old contradictory value.
    for alias in ("old_text", "current_text", "current_old_text"):
        if alias in runtime:
            runtime[alias] = current
    return runtime


def _style_repair_runtime_intent(task, review, original_preflight, approved_failure):
    intent = task["intent"]
    obs = _recovery_observation(task, review, approved_failure, STYLE_REPAIR_SCHEMA)
    old, start, end = _original_prose_span(task, original_preflight)
    replacement, final = intent.get("replacement_text"), intent.get("expected_text")
    if not isinstance(replacement, str) or not replacement or final != old[:start] + replacement + old[end:]:
        raise BatchError("style repair must retain the exact original final text")
    end = start + len(replacement)
    if (obs["current_text"] != final or obs["selected_span_text"] != replacement
            or type(obs["selected_span_start"]) is not int or type(obs["selected_span_end"]) is not int
            or obs["selected_span_start"] != start or obs["selected_span_end"] != end):
        raise BatchError("style repair requires correct final text and the exact original final span")
    expected = _style_cells(final, intent.get("expected_inline_style_runs"))
    actual = _style_cells(final, obs["observed_inline_style_runs"])
    target = expected[start]
    if type(target.get("bold")) is not bool or any(style != target for style in expected[start:end]):
        raise BatchError("style repair requires one uniform boolean-bold final span")
    wrong = dict(target, bold=not target["bold"])
    if actual != expected[:start] + [wrong] * (end - start) + expected[end:]:
        raise BatchError("style repair permits only the exact span's inverted bold, with unchanged outside styles")
    runtime = copy.deepcopy(intent)
    runtime.update(expected_old_text=final, expected_selected_span=replacement,
                   selected_span_text=replacement, selected_span_start=start, selected_span_end=end,
                   prose_style_action={"key": "Meta+b", "attribute": "bold",
                                       "from": wrong["bold"], "to": target["bold"]})
    for alias in ("old_text", "current_text", "current_old_text"):
        if alias in runtime:
            runtime[alias] = final
    return runtime


def _refined_runtime_intent(task, review):
    intent = task["intent"]
    required = {"schema", "task_key", "cause_changed", "decision_ref", "audit_ref",
                "safe_state_ref", "original_span", "refined_span", "safe_prose_observation"}
    if not isinstance(review, dict) or set(review) != required or review["schema"] != SPAN_REFINEMENT_SCHEMA:
        raise BatchError("span refinement requires its exact documented review schema")
    for key in {"task_key", "cause_changed", "decision_ref", "audit_ref", "safe_state_ref"}:
        if not _nonblank(review[key]):
            raise BatchError(f"span refinement requires nonblank {key}")
    if task["stage"] != "author" or intent["recipe_id"] != "prose_inline_v1" or review["task_key"] != task["task_key"]:
        raise BatchError("span refinement is same-task author prose only")
    text = intent.get("expected_text")
    original = intent.get("expected_selection_offsets")
    if (not isinstance(text, str) or text != intent.get("expected_old_text")
            or not isinstance(original, dict) or set(original) != {"start", "end"}):
        raise BatchError("span refinement requires a same-value task with frozen original offsets")
    start, end = original["start"], original["end"]
    if (type(start) is not int or type(end) is not int or not 0 <= start < start + 1 < end <= len(text)
            or intent.get("expected_selected_span") != text[start:end]
            or intent.get("replacement_text") != text[start:end]
            or review["original_span"] != {"start": start, "end": end, "text": text[start:end]}
            or review["refined_span"] != {"start": start + 1, "end": end, "text": text[start + 1:end]}):
        raise BatchError("span refinement may only preserve the first original character and shrink start by +1")
    styles = _style_cells(text, intent.get("expected_inline_style_runs"))
    if styles[start].get("bold") is not False or any(style != styles[start] for style in styles[start:end]):
        raise BatchError("span refinement requires a uniformly nonbold original span")
    obs = review["safe_prose_observation"]
    keys = REPAIR_OBSERVATION_KEYS | (UPDATE_OBSERVATION_KEYS if "verified_target" in task else set())
    if "runtime_locator" in task:
        keys |= BINDING_OBSERVATION_KEYS
    if (not isinstance(obs, dict) or set(obs) != keys or obs["task_key"] != task["task_key"]
            or obs["observed_scope"] != _apply_runtime_locator(task, copy.deepcopy(intent))["scope"] or obs["current_text"] != text
            or obs["selected_span_text"] != text[start + 1:end]
            or type(obs["selected_span_start"]) is not int or type(obs["selected_span_end"]) is not int
            or obs["selected_span_start"] != start + 1 or obs["selected_span_end"] != end
            or not _observed_ref(obs["observed_result_ref"])
            or _style_cells(text, obs["observed_inline_style_runs"]) != styles):
        raise BatchError("span refinement requires actual same-text/style/scope and refined-selection evidence")
    if "verified_target" in task:
        _check_update_target(task, obs)
    _check_binding_observation(task, obs)
    runtime = copy.deepcopy(intent)
    runtime.update(expected_selected_span=text[start + 1:end], replacement_text=text[start + 1:end],
                   selected_span_text=text[start + 1:end], selected_span_start=start + 1, selected_span_end=end,
                   expected_selection_offsets={"start": start + 1, "end": end})
    return runtime


def _content_runtime_intent(task: dict[str, Any], phase: str = "preflight") -> dict[str, Any]:
    """Return a detached intent for dispatch; postcheck always uses sealed final expectations.

    Callers must validate the state integrity and current pending identity first.
    A repair only substitutes its reviewed preimage, never source/scope/payload/final.
    """
    if phase not in {"preflight", "postcheck"}:
        raise BatchError("runtime intent phase must be preflight or postcheck")
    repair = task.get("bounded_repair")
    refinement = task.get("span_refinement")
    if refinement is not None:
        if (repair is not None or not isinstance(refinement, dict)
                or refinement.get("review_sha256") != _review_digest(refinement.get("review", {}))
                or refinement.get("approved_attempts") != 0):
            raise BatchError("span refinement seal is invalid or conflicts with recovery")
        runtime = _refined_runtime_intent(task, refinement["review"])
        return runtime if phase == "preflight" else copy.deepcopy(task["intent"])
    if repair is None:
        return copy.deepcopy(task["intent"])
    if (not isinstance(repair, dict) or task.get("recovery_count") != 1
            or repair.get("review_sha256") != _review_digest(repair.get("review", {}))
            or repair.get("approved_failure") not in task.get("failure_history", [])):
        raise BatchError("bounded repair seal or preserved failure history is invalid")
    helper = _style_repair_runtime_intent if repair.get("kind") == "style_only" else _repair_runtime_intent
    runtime = helper(task, repair["review"], repair.get("original_preflight_observation"), repair.get("approved_failure"))
    return runtime if phase == "preflight" else copy.deepcopy(task["intent"])


def effective_runtime_intent(task: dict[str, Any], phase: str = "preflight") -> dict[str, Any]:
    return _apply_runtime_locator(task, _content_runtime_intent(task, phase))


def _check_binding_observation(task, observation):
    if "runtime_locator" not in task:
        return
    if (observation.get("observed_binding") != task["runtime_binding"]
            or observation.get("observed_locator") != task["runtime_locator"]
            or not _observed_ref(observation.get("binding_result_ref"))
            or not _observed_ref(observation.get("locator_result_ref"))):
        raise BatchError("fresh observation must prove current binding epoch and stable target locator")


def _check_observation(
    task: dict[str, Any], observation: dict[str, Any], phase: str,
    *, failed_reobservation: bool = False,
) -> dict[str, Any]:
    recipe = task["intent"]["recipe_id"]
    allowed = set(PRE_OBSERVATION_KEYS[recipe] if phase == "preflight" else POST_OBSERVATION_KEYS[recipe])
    if recipe == "sheet_structure_v1" and task["intent"].get("operation") == "append_rows":
        allowed = set(APPEND_PRE_OBSERVATION_KEYS if phase == "preflight" else APPEND_POST_OBSERVATION_KEYS)
    if phase == "preflight" and ("bounded_repair" in task or "span_refinement" in task):
        allowed = set(REPAIR_OBSERVATION_KEYS)
    if recipe == "prose_inline_v1" and "native_table_cell" in task["intent"]:
        allowed.update({"observed_native_table_cell", "native_table_cell_result_ref"})
        if phase == "preflight":
            allowed.update({"observed_before_inline_style_runs", "observed_cell_selection", "cell_selection_result_ref"})
    if "verified_target" in task:
        allowed.update(UPDATE_OBSERVATION_KEYS)
    if "draft_context" in task:
        allowed.update(DRAFT_OBSERVATION_KEYS)
    if "runtime_locator" in task:
        allowed.update(BINDING_OBSERVATION_KEYS)
    if task["stage"] == "sync":
        allowed.update({"observed_owner_identity", "owner_identity_result_ref"})
    if phase == "postcheck" and failed_reobservation:
        allowed.update(FAILED_REOBSERVATION_KEYS)
    if phase == "preflight" and recipe == "sheet_values_v1":
        allowed.add("observed_paste_control")
    unknown = set(observation) - allowed
    if unknown:
        raise BatchError(f"observation contains fields outside explicit allowlist: {sorted(unknown)[0]}")
    if "task_key" not in observation or not _nonblank(observation["task_key"]):
        raise BatchError("observation.task_key is mandatory")
    if observation["task_key"] != task["task_key"]:
        raise BatchError("observation.task_key does not match current task")
    effective = effective_runtime_intent(task, phase)
    if phase == "preflight" and recipe == "sheet_values_v1":
        if "observed_paste_control" in observation:
            resume.paste_control(effective, observation["observed_paste_control"])
        elif "transport_repair" in task:
            raise BatchError("transport repair requires freshly resolved native Paste index evidence")
    for key, value in observation.items():
        if key != "task_key" and key in effective and effective[key] != value:
            raise BatchError(f"observation cannot override frozen expected field: {key}")
    if "observed_scope" in observation and observation["observed_scope"] != effective["scope"]:
        raise BatchError("observation cannot override frozen scope")
    _check_binding_observation(task, observation)
    if phase == "preflight" and "observed_scope" not in observation:
        raise BatchError("preflight observation must include observed_scope")
    if phase == "postcheck" and "observed_scope" not in observation:
        raise BatchError("postcheck observation must include observed_scope")
    if task["stage"] == "sync":
        _check_owner_identity(task["intent"], observation)
    if "verified_target" in task:
        _check_update_target(task, observation)
    if "draft_context" in task:
        if (observation.get("observed_draft_context") != task["draft_context"][phase]
                or not _observed_ref(observation.get("draft_context_result_ref"))):
            raise BatchError("existing_draft requires fresh unique current-period/template/boundary evidence before and after each write")
    if phase == "preflight" and ("bounded_repair" in task or "span_refinement" in task):
        revision = task.get("bounded_repair", task.get("span_refinement"))
        audited = revision["review"]["safe_prose_observation"]
        if not _observed_ref(observation.get("observed_result_ref")):
            raise BatchError("bounded repair preflight requires fresh actual observation evidence")
        for key in PRE_OBSERVATION_KEYS[recipe]:
            if observation.get(key) != audited[key]:
                raise BatchError(f"bounded repair preimage changed since audit: {key}")
        if _style_cells(observation["current_text"], observation.get("observed_inline_style_runs")) != _style_cells(audited["current_text"], audited["observed_inline_style_runs"]):
            raise BatchError("bounded repair styles changed since audit")
    merged = effective
    merged.update(observation)
    merged["phase"] = phase
    return _canonical_binding_intent(task, merged, phase)


def _check_update_target(task: dict[str, Any], observation: dict[str, Any]) -> None:
    target = task["verified_target"]
    scope = target["scope"]
    expected = {"url": scope["url"], "anchor": scope["anchor"],
                "owner": target["owner"], "period": target["period"]}
    if "sheet" in target:
        expected.update(sheet=target["sheet"], range=target["range"])
    if (observation.get("observed_target_identity") != expected
            or not _observed_ref(observation.get("target_identity_result_ref"))):
        raise BatchError("bounded update requires fresh same-target identity and actual evidence before/after writing")


def _check_owner_identity(intent: dict[str, Any], observation: dict[str, Any]) -> None:
    """Bind supporting-sheet coordinates to a freshly observed owner row.

    This checks supplied evidence, not the browser. Legacy sync intents without
    an owner binding must be re-resolved before another write, never guessed.
    """
    expected = _validate_sync_owner_binding(intent)
    if observation.get("observed_owner_identity") != expected:
        raise BatchError("sync observed owner identity differs from frozen owner/row")
    if not _nonblank(observation.get("owner_identity_result_ref")):
        raise BatchError("sync requires actual owner-labelled UI evidence reference")


def _copy_gate(task: dict[str, Any], observation: dict[str, Any]) -> None:
    intent = task["intent"]
    expected = intent["expected_toc_prefix"]
    if observation.get("observed_toc_prefix") != expected:
        raise BatchError("copy gate: observed_toc_prefix differs from frozen expected_toc_prefix")
    if (type(observation.get("target_heading_count")) is not int
            or observation["target_heading_count"] != intent["expected_target_heading_count"]):
        raise BatchError("copy gate: target_heading_count must equal frozen expectation")
    if observation.get("source_unchanged") is not intent["expected_source_unchanged"]:
        raise BatchError("copy gate: source_unchanged differs from frozen expectation")
    expected_counts = intent["expected_section_counts"]
    observed_counts = observation.get("section_counts")
    if (not isinstance(observed_counts, dict)
            or any(type(count) is not int or count != 1 for count in observed_counts.values())
            or observed_counts != expected_counts):
        raise BatchError("copy gate: section_counts differ from frozen expectations")


def _copy_pre_gate(task: dict[str, Any], observation: dict[str, Any]) -> None:
    """R1 pre-copy guard: source/history exist and target is not already present."""
    expected = task["intent"]["expected_toc_prefix"]
    if observation.get("observed_toc_prefix") != expected[1:]:
        raise BatchError("copy preflight gate: observed_toc_prefix must equal frozen source/history prefix")
    if type(observation.get("target_heading_count")) is not int or observation["target_heading_count"] != 0:
        raise BatchError("copy preflight gate: target_heading_count must be zero before copy")


def _block(state: dict[str, Any], task: dict[str, Any], evidence: Any, reason: str, origin: str) -> None:
    failure = {"evidence": evidence, "reason": reason, "origin": origin, "at": _now()}
    state.setdefault("blocked_routes", {})[task["route_key"]] = {
        "task_key": task["task_key"], "evidence": evidence, "reason": reason,
        "origin": origin, "at": _now()
    }
    task["status"] = "failed"
    task.setdefault("failure_history", []).append(failure)
    task["failure"] = failure


def _emit(value: dict[str, Any], code: int = 0) -> int:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))
    return code


def cmd_init(args: argparse.Namespace) -> int:
    plan_path = Path(args.plan).expanduser().resolve()
    state_path = Path(args.state).expanduser().resolve()
    with _operation_lock(state_path):
        if state_path.exists():
            return _emit({"ok": False, "error": "refusing to overwrite existing state"}, 2)
        plan = _json_file(plan_path, "plan")
        if plan.get("schema") == BOOTSTRAP_PLAN_SCHEMA:
            tasks, keys, identity = _validate_bootstrap_plan(plan, plan_path)
            plan_variant = "copy_bootstrap"
        elif plan.get("schema") == UPDATE_PLAN_SCHEMA:
            tasks, keys, identity = _validate_update_plan(plan, plan_path)
            plan_variant = "bounded_update"
        else:
            tasks, keys = _validate_plan(plan, plan_path)
            identity = _validate_run_identity(plan.get("run_identity"), tasks[0], plan.get("replay"))
            plan_variant = "full_v1"
        state = {
            "schema": STATE_SCHEMA, "run_id": plan["run_id"], "plan_file": str(plan_path),
            "plan_sha256": _sha256(plan_path), "required_task_keys": keys,
            "tasks": [{**task, "status": "outstanding", "attempts": 0, "recovery_count": 0} for task in tasks],
            "blocked_routes": {}, "created_at": _now(), "not_verified": True,
            "plan_variant": plan_variant,
        }
        if identity is not None:
            state["run_identity"] = identity
        if "replay" in plan:
            state["replay"] = copy.deepcopy(plan["replay"])
        if plan_variant == "bounded_update":
            for key in ("mode", "authorization_ref", "prior_acceptance_ref", "draft_preflight", "parent_completion"):
                if key in plan:
                    state[key] = plan[key]
        _atomic_save(state_path, state)
        return _emit({"ok": True, "status": "INITIALIZED", "state": str(state_path), "run_id": state["run_id"], "task_count": len(tasks), "plan_variant": plan_variant})


def cmd_attach(args: argparse.Namespace) -> int:
    """Seal a complete v1 plan onto a completed copy-only bootstrap state."""
    state_path = Path(args.state).expanduser().resolve()
    attached_path = Path(args.plan).expanduser().resolve()
    with _operation_lock(state_path):
        state = _load_state(state_path)
        _validate_integrity(state)
        if state.get("plan_variant") != "copy_bootstrap":
            return _emit({"ok": False, "error": "attach requires a copy bootstrap state"}, 2)
        if state.get("attached_plan_file") is not None:
            return _emit({"ok": False, "error": "a full plan is already attached and sealed"}, 2)
        copy_task = state["tasks"][0]
        if copy_task.get("status") != "done":
            return _emit({"ok": False, "status": "COPY_NOT_COMPLETE", "error": "attach requires the copy task to be completed successfully"}, 2)

        plan = _json_file(attached_path, "attached plan")
        tasks, keys = _validate_plan(plan, attached_path)
        if plan.get("run_id") != state.get("run_id"):
            return _emit({"ok": False, "error": "attached plan run_id differs from bootstrap run_id"}, 2)
        identity = _validate_run_identity(plan.get("run_identity"), tasks[0], plan.get("replay"))
        if identity != state.get("run_identity"):
            return _emit({"ok": False, "error": "attached plan run_identity differs from bootstrap run_identity"}, 2)
        if plan.get("replay") != state.get("replay"):
            return _emit({"ok": False, "error": "attached plan replay authorization differs from bootstrap replay authorization"}, 2)
        frozen_copy = {field: copy_task[field] for field in ("task_key", "stage", "route_key", "intent")}
        if tasks[0] != frozen_copy:
            return _emit({"ok": False, "error": "attached plan copy task differs from frozen bootstrap copy task"}, 2)
        _validate_staged_task_bindings(tasks, identity)

        # Preserve the exact completed copy checkpoint, including observations,
        # failure history, attempts, and recovery history; append only new work.
        state["tasks"] = [copy_task] + [
            {**task, "status": "outstanding", "attempts": 0, "recovery_count": 0}
            for task in tasks[1:]
        ]
        state["required_task_keys"] = keys
        state["attached_plan_file"] = str(attached_path)
        state["attached_plan_sha256"] = _sha256(attached_path)
        state["attached_at"] = _now()
        _atomic_save(state_path, state)
        return _emit({
            "ok": True,
            "status": "DATA_ATTACHED",
            "run_id": state["run_id"],
            "task_count": len(tasks),
            "remaining_task_count": len(tasks) - 1,
        })


def _resume_runtime(state_path, state):
    path = state_path.with_suffix(state_path.suffix + ".runtime.json")
    if path.exists():
        return _json_file(path, "resume runtime")
    return {"run_id": state["run_id"], "identity": state["run_identity"], "tickets": {}}


def _check_resume_runtime(state_path, state):
    if state.get("dependency_reviews") or any("transport_repair" in t for t in state["tasks"]):
        resume.inflight_barrier(state, _resume_runtime(state_path, state))


def _resume_entry(review_path, review, state):
    return {"review_file": {"path": str(review_path), "sha256": _sha256(review_path)},
            "review_sha256": resume.digest(review), "progress_checkpoint": _binding_progress_checkpoint(state),
            "done_receipts": {t["task_key"]: resume.digest(t) for t in state["tasks"] if t["status"] == "done"}}


def cmd_approve_dependencies(args: argparse.Namespace) -> int:
    state_path, review_path = Path(args.state).resolve(), Path(args.review).resolve()
    runtime_path = state_path.with_suffix(state_path.suffix + ".runtime.json")
    with _operation_lock(runtime_path), _operation_lock(state_path):
        state = _load_state(state_path)
        _validate_integrity(state)
        resume.assert_quiescent(state, _resume_runtime(state_path, state))
        review = _json_file(review_path, "dependency review")
        resume.review_base(review, state, state_path, "weekly-dependency-review.v1")
        resume.validate_graph(review, state)
        previous = state.get("dependency_reviews", [])
        if previous and resume.sealed_review(previous[-1], state)["depends_on"] != review["depends_on"]:
            raise BatchError("subsequent dependency review may update audits, not rewrite the frozen graph")
        by_key = {t["task_key"]: t for t in state["tasks"]}
        for key, audit in review["failure_audits"].items():
            if by_key[key]["status"] != "failed" or audit["failure_sha256"] != resume.digest(by_key[key].get("failure")):
                raise BatchError("dependency audit must bind the current failed task and latest failure")
        state.setdefault("dependency_reviews", []).append(_resume_entry(review_path, review, state))
        _atomic_save(state_path, state)
        return _emit({"ok": True, "status": "DEPENDENCIES_APPROVED", "not_verified": True,
                      "task_count": len(state["tasks"]), "next": _current_index(state)})


def cmd_transport_repair(args: argparse.Namespace) -> int:
    state_path, review_path = Path(args.state).resolve(), Path(args.review).resolve()
    runtime_path = state_path.with_suffix(state_path.suffix + ".runtime.json")
    with _operation_lock(runtime_path), _operation_lock(state_path):
        state = _load_state(state_path)
        _validate_integrity(state)
        resume.assert_quiescent(state, _resume_runtime(state_path, state))
        review = _json_file(review_path, "transport repair review")
        resume.review_base(review, state, state_path, "weekly-transport-repair.v1")
        task = next((t for t in state["tasks"] if t["task_key"] == review.get("task_key")), None)
        if task is None:
            raise BatchError("transport repair task is not in the frozen run")
        resume.validate_transport(review, task, effective_runtime_intent(task))
        deps = (resume.sealed_review(state["dependency_reviews"][-1], state)["depends_on"]
                if state.get("dependency_reviews") else resume.required_dependencies(state))
        by_key = {t["task_key"]: t for t in state["tasks"]}
        if any(by_key[k]["status"] != "done" for k in deps[task["task_key"]]):
            raise BatchError("transport repair cannot cross an unfinished dependency")
        entry = _resume_entry(review_path, review, state)
        entry.update(approved_failure=copy.deepcopy(task["failure"]), original_attempts=task["attempts"],
                     original_recovery_count=task["recovery_count"], consumed=False)
        task["transport_repair"] = entry
        task["status"] = "outstanding"
        _atomic_save(state_path, state)
        return _emit({"ok": True, "status": "TRANSPORT_REPAIR_APPROVED", "task_key": task["task_key"],
                      "additional_dispatch_limit": 1, "attempts": task["attempts"],
                      "recovery_count": task["recovery_count"], "not_verified": True})


def _existing_noop_task(task, *, completed=False):
    intent = task["intent"]
    forbidden = {"failure", "failure_history", "attempt_history", "bounded_repair", "span_refinement",
                 "transport_repair", "preflight_observation"}
    if not completed:
        forbidden.update({"postcheck_observation", "done_at"})
    if (task.get("status") != ("done" if completed else "outstanding")
            or type(task.get("attempts")) is not int or task["attempts"] != 0
            or type(task.get("recovery_count")) is not int or task["recovery_count"] != 0
            or forbidden.intersection(task) or task.get("stage") != "author"
            or intent.get("recipe_id") != "prose_inline_v1" or not isinstance(intent.get("native_table_cell"), dict)
            or not isinstance(intent.get("expected_old_text"), str)
            or intent.get("expected_old_text") != intent.get("expected_text")):
        raise BatchError("reconcile-existing only accepts an unattempted, unrepaired native-cell frozen text noop")


def _existing_review_observation(task, review):
    intent = task["intent"]
    binding = task.get("runtime_binding")
    if (review.get("schema") != "weekly-reconcile-existing.v1" or review.get("task_key") != task["task_key"]
            or review.get("read_only") is not True or review.get("reconcile_existing_authorized") is not True
            or review.get("source_sha256") != intent["expected_source_sha256"]
            or _sha256(Path(intent["source_file"])) != intent["expected_source_sha256"]
            or not isinstance(binding, dict) or not binding.get("epoch")
            or review.get("controller_binding") != binding):
        raise BatchError("reconcile-existing review must bind this source, controller epoch and explicit readonly authority")
    observation = _json_file(resume.evidence(review["observation"]), "existing-cell observation")
    failures = check(_check_observation(task, observation, "postcheck"))
    if failures:
        raise BatchError("existing-cell complete postcheck failed: " + "; ".join(failures))
    return observation


def _validate_existing_reconciliations(state):
    for task in state["tasks"]:
        if ("existing_reconciliation" not in task and task.get("completion_mode") != "verified_existing"
                and not (task.get("status") == "done" and task.get("attempts") == 0)):
            continue
        _existing_noop_task(task, completed=True)
        if task.get("completion_mode") != "verified_existing":
            raise BatchError("existing-cell receipt is missing its explicit completion mode")
        review = resume.sealed_review(task["existing_reconciliation"], state)
        observation = _existing_review_observation(task, review)
        if task.get("postcheck_observation") != observation:
            raise BatchError("existing-cell receipt differs from its hashed actual observation")


def cmd_reconcile_existing(args: argparse.Namespace) -> int:
    """Record an already-final frozen native-cell noop; never stage or send input."""
    state_path, review_path = Path(args.state).resolve(), Path(args.review).resolve()
    runtime_path = state_path.with_suffix(state_path.suffix + ".runtime.json")
    with _operation_lock(runtime_path), _operation_lock(state_path):
        state = _load_state(state_path)
        _validate_integrity(state)
        if not runtime_path.is_file():
            raise BatchError("reconcile-existing requires the existing controller runtime")
        runtime = _resume_runtime(state_path, state)
        resume.assert_quiescent(state, runtime)
        review = _json_file(review_path, "existing-cell review")
        resume.review_base(review, state, state_path, "weekly-reconcile-existing.v1")
        index = _current_index(state)
        if index is None or state["tasks"][index]["task_key"] != review.get("task_key"):
            raise BatchError("reconcile-existing must name the current outstanding task")
        task = state["tasks"][index]
        _existing_noop_task(task)
        if ("existing_reconciliation" in task or "completion_mode" in task
                or runtime.get("binding") != task.get("runtime_binding")
                or any(t.get("task_key") == task["task_key"] for t in runtime.get("tickets", {}).values())):
            raise BatchError("existing-cell task already has an outcome/ticket or its controller epoch changed")
        observation = _existing_review_observation(task, review)
        entry = _resume_entry(review_path, review, state)
        task.update(status="done", completion_mode="verified_existing", existing_reconciliation=entry,
                    postcheck_observation=observation, done_at=_now())
        _validate_integrity(state)
        _atomic_save(state_path, state)
        return _emit({"ok": True, "status": "DONE", "task_key": task["task_key"],
                      "completion_mode": "verified_existing", "attempts": 0,
                      "additional_write_performed": False, "next": _current_index(state)})


def cmd_next(args: argparse.Namespace) -> int:
    state_path = Path(args.state).expanduser().resolve()
    with _operation_lock(state_path):
        state = _load_state(state_path)
        _validate_integrity(state)
        _check_resume_runtime(state_path, state)
        index = _current_index(state)
        if index is None:
            if state.get("plan_variant") == "copy_bootstrap" and state.get("attached_plan_file") is None:
                return _emit({
                    "ok": True,
                    "status": "WAIT_FOR_DATA",
                    "not_verified": True,
                    "message": "Copy checkpoint is complete; attach one matching complete weekly-batch.v1 plan before authoring.",
                })
            _validate_canonical_consumers(state["tasks"], final=True)
            return _emit({"ok": True, "status": "READY_FOR_FINAL_QA", "verification": "NOT_VERIFIED", "not_verified": True, "message": "Existing independent saved/reloaded QA still owns final verification."})
        task = state["tasks"][index]
        status = "AUDIT_PENDING" if task["status"] == "pending" else ("NEXT_TASK" if task["status"] == "outstanding" else "BLOCKED")
        return _emit({"ok": True, "status": status, "current": _task_result(task)})


def cmd_begin(args: argparse.Namespace) -> int:
    state_path = Path(args.state).expanduser().resolve()
    observation = _read_observation(args.observation, "observation")
    with _operation_lock(state_path):
        state = _load_state(state_path)
        _validate_integrity(state)
        _check_resume_runtime(state_path, state)
        index = _current_index(state)
        if index is None:
            if state.get("plan_variant") == "copy_bootstrap" and state.get("attached_plan_file") is None:
                return _emit({"ok": False, "status": "WAIT_FOR_DATA", "error": "copy is complete; attach the matching full plan before authoring"}, 2)
            return _emit({"ok": False, "error": "all tasks are complete; final QA is independent"}, 2)
        task = state["tasks"][index]
        if task["status"] == "pending":
            return _emit({"ok": False, "status": "AUDIT_PENDING", "error": "pending task cannot be replayed; audit or recover first"}, 2)
        if task["status"] != "outstanding":
            return _emit({"ok": False, "status": "BLOCKED", "error": "current route is blocked; recover with reviewed cause change"}, 2)
        block = state.get("blocked_routes", {}).get(task["route_key"])
        transport_repair = task.get("transport_repair")
        repaired = transport_repair is not None and transport_repair.get("consumed") is False
        if transport_repair is not None and not repaired:
            return _emit({"ok": False, "status": "BLOCKED", "error": "reviewed transport repair is already consumed"}, 2)
        if block and not repaired and not (task.get("recovery_count", 0) == 1 and block.get("recovery_approved") is True):
            return _emit({"ok": False, "status": "BLOCKED", "error": "route is blocked in persisted state"}, 2)
        try:
            runtime_intent = _check_observation(task, observation, "preflight")
            if task["stage"] == "copy":
                _copy_pre_gate(task, observation)
            failures = check(runtime_intent)
        except BatchError as exc:
            return _emit({"ok": False, "status": "PREFLIGHT_REJECTED", "error": str(exc)}, 2)
        if failures:
            return _emit({"ok": False, "status": "PREFLIGHT_REJECTED", "failures": failures}, 2)
        # This is the durable barrier before any UI write is attempted.
        task["status"] = "pending"
        task["attempts"] += 1
        if transport_repair is not None:
            transport_repair["consumed"] = True
        task["preflight_observation"] = observation
        task["pending_at"] = _now()
        _atomic_save(state_path, state)
        return _emit({"ok": True, "status": "PENDING_UI_WRITE", "current": _task_result(task), "message": "Preflight passed; state persisted before UI write. This queue is not a CUA interceptor."})


def _postcheck_errors(task, observation, *, failed_reobservation=False):
    """Validate the same persisted before/current after pair without any write."""
    if task.get("completion_mode") == "verified_existing":
        _existing_noop_task(task, completed=True)
        entry = task["existing_reconciliation"]
        review = _json_file(resume.evidence(entry["review_file"]), "existing-cell review")
        if entry.get("review_sha256") != resume.digest(review):
            raise BatchError("existing-cell review seal changed")
        if observation != _existing_review_observation(task, review):
            raise BatchError("existing-cell postcheck differs from the sealed actual observation")
        return []
    if "preflight_observation" not in task:
        raise BatchError("pending task has no persisted preflight observation")
    _check_observation(task, observation, "postcheck", failed_reobservation=failed_reobservation)
    merged_obs = copy.deepcopy(task["preflight_observation"])
    merged_obs.update(observation)
    # A preflight selection is not a fresh postcheck selection. Preserve its
    # original evidence, but do not test its old zone as a new-epoch observation.
    # Current postcheck independently validates cell identity/text/styles.
    if "native_table_cell" in task["intent"]:
        merged_obs.pop("observed_cell_selection", None)
        merged_obs.pop("cell_selection_result_ref", None)
    runtime_intent = effective_runtime_intent(task, "postcheck")
    runtime_intent.update(merged_obs)
    runtime_intent["phase"] = "postcheck"
    runtime_intent = _canonical_binding_intent(task, runtime_intent, "postcheck")
    if task["stage"] == "copy":
        _copy_gate(task, merged_obs)
    return check(runtime_intent)


def cmd_record(args: argparse.Namespace) -> int:
    state_path = Path(args.state).expanduser().resolve()
    observation = _read_observation(args.observation, "observation")
    with _operation_lock(state_path):
        state = _load_state(state_path)
        _validate_integrity(state)
        index = _current_index(state)
        if index is None:
            return _emit({"ok": False, "error": "no pending current task"}, 2)
        task = state["tasks"][index]
        if task["status"] not in {"pending", "failed"}:
            return _emit({"ok": False, "status": "NOT_PENDING", "error": "record requires the pending or failed current task"}, 2)
        failed_reobservation = task["status"] == "failed"
        if failed_reobservation:
            failure = task.get("failure")
            if (not isinstance(failure, dict)
                    or observation.get("reobservation_of_failure_evidence") != failure.get("evidence")
                    or observation.get("write_call_settled") is not True
                    or observation.get("write_outcome_audited") is not True
                    or not _nonblank(observation.get("reobservation_audit_ref"))
                    or observation.get("additional_write_performed") is not False):
                return _emit({
                    "ok": False,
                    "status": "BLOCKED",
                    "error": "failed readback requires a settled, audited, non-writing reobservation bound to the latest failure",
                }, 2)
        try:
            failures = _postcheck_errors(task, observation, failed_reobservation=failed_reobservation)
        except BatchError as exc:
            failures = [str(exc)]
        if failures:
            _block(state, task, observation.get("observed_result_ref", "postcheck"),
                   "; ".join(failures), "postcheck_rejected")
            task["postcheck_observation"] = observation
            _atomic_save(state_path, state)
            return _emit({"ok": False, "status": "BLOCKED", "task_key": task["task_key"], "route_key": task["route_key"], "failures": failures}, 2)
        task["status"] = "done"
        task["postcheck_observation"] = observation
        task["done_at"] = _now()
        state.get("blocked_routes", {}).pop(task["route_key"], None)
        _atomic_save(state_path, state)
        return _emit({"ok": True, "status": "DONE", "task_key": task["task_key"], "reobserved_after_failure": bool(task.get("failure_history")), "next": _current_index(state)})


def cmd_fail(args: argparse.Namespace) -> int:
    state_path = Path(args.state).expanduser().resolve()
    with _operation_lock(state_path):
        state = _load_state(state_path)
        _validate_integrity(state)
        index = _current_index(state)
        if index is None or state["tasks"][index]["status"] != "pending":
            return _emit({"ok": False, "error": "fail requires the pending current task"}, 2)
        if not _nonblank(args.reason) or not _nonblank(args.evidence):
            return _emit({"ok": False, "error": "evidence and reason must be nonblank"}, 2)
        task = state["tasks"][index]
        _block(state, task, args.evidence, args.reason, "ui_failure")
        _atomic_save(state_path, state)
        return _emit({"ok": True, "status": "BLOCKED", "task_key": task["task_key"], "route_key": task["route_key"]})


def cmd_recover(args: argparse.Namespace) -> int:
    state_path = Path(args.state).expanduser().resolve()
    review = _read_observation(args.review, "review")
    with _operation_lock(state_path):
        state = _load_state(state_path)
        _validate_integrity(state)
        index = _current_index(state)
        if index is None:
            return _emit({"ok": False, "error": "no current task to recover"}, 2)
        task = state["tasks"][index]
        if "transport_repair" in task:
            return _emit({"ok": False, "error": "transport repair cannot renew ordinary recovery"}, 2)
        required = (
            "task_key", "cause_changed", "decision_ref", "audit_ref",
            "failed_route_key", "failure_evidence", "safe_state_ref",
        )
        missing = [key for key in required if not _nonblank(review.get(key))]
        if missing:
            return _emit({"ok": False, "error": f"review requires nonblank {missing[0]}"}, 2)
        if review["task_key"] != task["task_key"]:
            return _emit({"ok": False, "error": "review.task_key does not match current task"}, 2)
        if task["status"] != "failed":
            return _emit({"ok": False, "error": "recover requires current failed task; audit a pending action with record or fail first"}, 2)
        if review["failed_route_key"] != task["route_key"]:
            return _emit({"ok": False, "error": "review.failed_route_key must equal the frozen failed route"}, 2)
        failure = task.get("failure")
        if not isinstance(failure, dict) or review["failure_evidence"] != failure.get("evidence"):
            return _emit({"ok": False, "error": "review.failure_evidence must bind the latest failed action"}, 2)
        if review.get("write_call_settled") is not True or review.get("write_outcome_audited") is not True:
            return _emit({"ok": False, "error": "recovery requires settled and audited write outcome"}, 2)
        if task.get("recovery_count", 0) >= 1:
            return _emit({"ok": False, "error": "one bounded recovery retry per task is already used"}, 2)
        if "span_refinement" in task:
            raise BatchError("refined-span failures need a separate reviewed diagnosis; cannot stack revisions")
        if task["stage"] == "copy":
            safe_observation = review.get("safe_copy_observation")
            if not isinstance(safe_observation, dict):
                return _emit({"ok": False, "error": "copy recovery requires safe_copy_observation"}, 2)
            try:
                runtime_intent = _check_observation(task, safe_observation, "preflight")
                _copy_pre_gate(task, safe_observation)
                failures = check(runtime_intent)
            except BatchError as exc:
                return _emit({"ok": False, "error": f"unsafe copy recovery observation: {exc}"}, 2)
            if failures:
                return _emit({"ok": False, "error": "unsafe copy recovery observation", "failures": failures}, 2)
        task["recovery_count"] = task.get("recovery_count", 0) + 1
        task["recovery_review"] = review
        task["status"] = "outstanding"
        task.pop("preflight_observation", None)
        task.pop("postcheck_observation", None)
        state.setdefault("blocked_routes", {})[task["route_key"]] = {
            "task_key": task["task_key"], "recovery_approved": True,
            "review": copy.deepcopy(review), "at": _now()
        }
        _atomic_save(state_path, state)
        return _emit({"ok": True, "status": "RECOVERY_APPROVED", "task_key": task["task_key"], "route_key": task["route_key"], "retry": 1})


def cmd_bounded_repair(args: argparse.Namespace, *, style_only: bool = False) -> int:
    """Approve one direct correction of an audited damaged inline span.

    This is not a write: begin must reobserve the approved preimage, then the
    external dispatcher may perform one action and record the original result.
    """
    state_path = Path(args.state).expanduser().resolve()
    review = _read_observation(args.review, "bounded repair review")
    with _operation_lock(state_path):
        state = _load_state(state_path)
        _validate_integrity(state)
        index = _current_index(state)
        if index is None:
            raise BatchError("no current failed task for bounded repair")
        task = state["tasks"][index]
        if task["status"] != "failed":
            raise BatchError("bounded repair requires current failed task; audit pending actions with record or fail first")
        if task.get("recovery_count", 0) >= 1:
            raise BatchError("one bounded recovery retry per task is already used")
        if "span_refinement" in task:
            raise BatchError("refined-span failures need a separate reviewed diagnosis; cannot stack revisions")
        failure = task.get("failure")
        history = task.get("failure_history")
        if (not isinstance(failure, dict) or not isinstance(history, list)
                or not history or failure != history[-1]):
            raise BatchError("bounded repair requires preserved latest failure history")
        original_preflight = copy.deepcopy(task.get("preflight_observation"))
        helper = _style_repair_runtime_intent if style_only else _repair_runtime_intent
        runtime = helper(task, review, original_preflight, failure)
        runtime = _apply_runtime_locator(task, runtime)
        runtime.update(copy.deepcopy(review["safe_prose_observation"]))
        runtime["phase"] = "preflight"
        failures = check(runtime)
        if failures:
            return _emit({"ok": False, "status": "BOUNDED_REPAIR_REJECTED", "failures": failures}, 2)

        # Keep all original input, effect, and failure evidence. The sealed task
        # intent is never edited, including its original old span and final text.
        task.setdefault("attempt_history", []).append({
            "attempt": task["attempts"],
            "preflight_observation": original_preflight,
            "postcheck_observation": copy.deepcopy(task.get("postcheck_observation")),
            "failure": copy.deepcopy(failure),
        })
        task["bounded_repair"] = {
            "review": copy.deepcopy(review), "review_sha256": _review_digest(review),
            "original_preflight_observation": original_preflight,
            "approved_failure": copy.deepcopy(failure), "approved_at": _now(),
        }
        if style_only:
            task["bounded_repair"]["kind"] = "style_only"
        task["recovery_count"] = 1
        task["recovery_review"] = copy.deepcopy(review)
        task["status"] = "outstanding"
        task.pop("preflight_observation", None)
        task.pop("postcheck_observation", None)
        state.setdefault("blocked_routes", {})[task["route_key"]] = {
            "task_key": task["task_key"], "recovery_approved": True,
            "review": copy.deepcopy(review), "at": _now(),
        }
        _atomic_save(state_path, state)
        return _emit({"ok": True, "status": "STYLE_REPAIR_APPROVED" if style_only else "BOUNDED_REPAIR_APPROVED", "retry": 1,
                      "current": _task_result(task), "not_verified": True})


def cmd_style_repair(args: argparse.Namespace) -> int:
    return cmd_bounded_repair(args, style_only=True)


def cmd_span_refinement(args: argparse.Namespace) -> int:
    state_path = Path(args.state).expanduser().resolve()
    review = _read_observation(args.review, "span refinement review")
    with _operation_lock(state_path):
        state = _load_state(state_path)
        _validate_integrity(state)
        index = _current_index(state)
        if index is None:
            raise BatchError("no current outstanding task for span refinement")
        task = state["tasks"][index]
        if (task["status"] != "outstanding" or task["attempts"] != 0
                or task.get("recovery_count", 0) != 0 or "span_refinement" in task or "bounded_repair" in task):
            raise BatchError("span refinement requires the current unattempted task with no prior revision")
        runtime = _refined_runtime_intent(task, review)
        runtime.update(copy.deepcopy(review["safe_prose_observation"]))
        runtime["phase"] = "preflight"
        failures = check(runtime)
        if failures:
            return _emit({"ok": False, "status": "SPAN_REFINEMENT_REJECTED", "failures": failures}, 2)
        task["span_refinement"] = {"review": copy.deepcopy(review), "review_sha256": _review_digest(review),
                                   "approved_attempts": 0, "approved_at": _now()}
        _atomic_save(state_path, state)
        return _emit({"ok": True, "status": "SPAN_REFINEMENT_APPROVED", "current": _task_result(task), "not_verified": True})


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Resumable local weekly execution queue (not a CUA interceptor).")
    sub = parser.add_subparsers(dest="command", required=True)
    init = sub.add_parser("init"); init.add_argument("--plan", required=True); init.add_argument("--state", required=True)
    attach = sub.add_parser("attach"); attach.add_argument("--plan", required=True); attach.add_argument("--state", required=True)
    nxt = sub.add_parser("next"); nxt.add_argument("--state", required=True)
    begin = sub.add_parser("begin"); begin.add_argument("--state", required=True); begin.add_argument("--observation", required=True)
    record = sub.add_parser("record"); record.add_argument("--state", required=True); record.add_argument("--observation", required=True)
    fail = sub.add_parser("fail"); fail.add_argument("--state", required=True); fail.add_argument("--evidence", required=True); fail.add_argument("--reason", required=True)
    recover = sub.add_parser("recover"); recover.add_argument("--state", required=True); recover.add_argument("--review", required=True)
    repair = sub.add_parser("bounded-repair"); repair.add_argument("--state", required=True); repair.add_argument("--review", required=True)
    style = sub.add_parser("style-repair"); style.add_argument("--state", required=True); style.add_argument("--review", required=True)
    refine = sub.add_parser("span-refinement"); refine.add_argument("--state", required=True); refine.add_argument("--review", required=True)
    for command in ("approve-dependencies", "transport-repair", "reconcile-existing"):
        reviewed = sub.add_parser(command); reviewed.add_argument("--state", required=True); reviewed.add_argument("--review", required=True)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    try:
        return {"init": cmd_init, "attach": cmd_attach, "next": cmd_next, "begin": cmd_begin, "record": cmd_record, "fail": cmd_fail, "recover": cmd_recover, "bounded-repair": cmd_bounded_repair, "style-repair": cmd_style_repair, "span-refinement": cmd_span_refinement,
                "approve-dependencies": cmd_approve_dependencies, "transport-repair": cmd_transport_repair,
                "reconcile-existing": cmd_reconcile_existing}[args.command](args)
    except (BatchError, OSError, ValueError, KeyError, TypeError) as exc:
        return _emit({"ok": False, "error": str(exc)}, 2)


if __name__ == "__main__":
    raise SystemExit(main())
