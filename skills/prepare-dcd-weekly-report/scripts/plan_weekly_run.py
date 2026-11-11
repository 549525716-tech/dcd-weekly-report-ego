#!/usr/bin/env python3
"""Pure dispatch preflight, not a browser driver, model switch or billing cap."""
import argparse
import json
from pathlib import Path
from resolve_continuation import resolve_continuation
from model_routing import inherits_session, spawn_args

MODES = {"full_week", "amendment", "sheet_update", "existing_draft", "deliver_existing", "audit_skill"}
POLICY = Path(__file__).resolve().parents[1] / "config" / "model-routing.json"
TEMPLATE_V2 = "weekly-2026-10-v2"


def observed_holder_metadata(value):
    """A role selector is not runtime identity; unknown holder data never forces transfer."""
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value and value not in {"inherit", "unknown"} else None


def plan(request, policy):
    if not isinstance(request, dict):
        raise ValueError("request must be an object")
    mode = request.get("mode")
    if mode not in MODES:
        raise ValueError("mode must be full_week, amendment, sheet_update, existing_draft, deliver_existing or audit_skill")
    for name in ("has_verified_period", "scope_resolved", "independent_local_work", "decision_requires_separate_actor"):
        if name in request and type(request[name]) is not bool:
            raise ValueError(f"{name} must be boolean")
    available = request.get("available_models", [])
    if not isinstance(available, list) or not all(isinstance(x, str) for x in available):
        raise ValueError("available_models must be an observed list of model IDs")
    for key in ("current_model", "current_reasoning_effort"):
        value = request.get(key)
        if value is not None and (not isinstance(value, str) or not value.strip() or value == "inherit"):
            raise ValueError(f"{key} must be observed runtime metadata or null, not an inheritance marker")
    artifacts = request.get("changed_artifacts", [])
    if not isinstance(artifacts, list) or not all(isinstance(x, str) and x for x in artifacts):
        raise ValueError("changed_artifacts must be a list of nonempty identifiers")
    if len(artifacts) != len(set(artifacts)):
        raise ValueError("changed_artifacts must not contain duplicates")
    out = {"mode": mode, "status": "READY", "advisory_only": True,
           "dispatch": [], "blockers": [], "controller": None,
           "copy_week": mode == "full_week", "rebuild_comparison": mode in {"full_week", "sheet_update"},
           "qa_scope": artifacts, "allowed_ui_write": mode in {"full_week", "amendment", "sheet_update", "existing_draft"},
           "fresh_target_preflight_required": mode in {"full_week", "amendment", "sheet_update", "existing_draft"},
           "forbidden": ["full_history_fork", "repeat_completed_write", "skip_saved_readback",
                         "new_unrequested_sheet", "modify_section4", "silent_model_fallback"]}
    template_id = request.get("template_id")
    if template_id is not None:
        if template_id not in {"weekly-legacy-v1", TEMPLATE_V2}:
            raise ValueError("unknown template_id: inspect the recipient's template before dispatch")
        out["template_id"] = template_id
    if template_id == TEMPLATE_V2:
        out["template_policy"] = {
            "reference": "references/template-v2.md",
            "layout": "config/weekly-template-v2.json",
            "protected": ["user_month_targets", "vehicle_daily_average", "independent_paid_section", "post_link_section"],
            "required_new_anchors": ["存量下降分析", "年度掉签回捞", "下周目标规划"],
            "daily_growth_basis": "monthly_daily_average",
            "source_screenshot_is_not_live_binding": True,
        }
        if out["allowed_ui_write"] and "report" in artifacts:
            from weekly_business_contract import validate_business_contract
            contract = request.get("weekly_business_contract")
            if contract is not None or request.get("source_backed_refresh_required") is True:
                try:
                    validate_business_contract(contract)
                    if contract["mode"] != mode:
                        raise ValueError("business contract mode must equal this invocation mode")
                    current = request.get("continuation", {}).get("identity", {})
                    if any(contract[k] != current.get(v) for k, v in (("owner", "owner"), ("report_url", "report_url"), ("period", "period"))):
                        raise ValueError("business contract scope differs from current authorized invocation")
                    out["template_policy"]["protected"] = ["user_month_targets", "post_link_section"] + [
                        name for field, name in (("daily_vehicle", "vehicle_daily_average"), ("independent_paid", "independent_paid_section"))
                        if field not in contract["required_fields"]]
                    out["template_policy"]["required_fields"] = contract["required_fields"]
                except (ValueError, KeyError, TypeError) as exc:
                    out["blockers"].append(str(exc))
            observed = request.get("template_preflight")
            if (not isinstance(observed, dict)
                    or observed.get("template_id") != TEMPLATE_V2
                    or observed.get("source_layout_matches") is not True
                    or any(not isinstance(observed.get(k), str) or not observed[k].strip()
                           for k in ("observation_ref", "location_archive_ref"))):
                out["blockers"].append("V2 report writes require current template and semantic-location preflight; never fall back to old positions")
    if mode == "full_week" and request.get("has_verified_period"):
        out["blockers"].append("verified period exists: choose bounded amendment or deliver_existing")
    if mode == "amendment" and not request.get("has_verified_period"):
        out["blockers"].append("amendment requires an identified current period and prior acceptance")
    if mode == "existing_draft":
        from run_weekly_batch import _validate_draft_preflight, BatchError
        packet = request.get("continuation", {})
        current = packet.get("identity", {}) if isinstance(packet, dict) else {}
        identity = {"owner": current.get("owner"), "report_url": current.get("report_url"),
                    "target_period": current.get("period"), "target_cutoff": request.get("target_cutoff"),
                    "scope_revision": request.get("scope_revision")}
        try:
            _validate_draft_preflight(request.get("draft_preflight"), identity)
        except (BatchError, OSError, TypeError, ValueError) as exc:
            out["blockers"].append(str(exc))
        if request.get("has_verified_period") is True or template_id != TEMPLATE_V2 or artifacts != ["report"]:
            out["blockers"].append("existing_draft is limited to the unaccepted existing V2 report; preserve accepted supporting work")
        out["qa_scope"] = ["entire_current_report", "protected_targets_and_deferred_sections", "history_boundaries"]
        out["rebind_supported"] = False
    if mode == "sheet_update":
        target = request.get("verified_target")
        continuation = request.get("continuation")
        identity = continuation.get("identity", {}) if isinstance(continuation, dict) else {}
        if not isinstance(identity, dict):
            identity = {}
        if not request.get("has_verified_period") or not isinstance(target, dict):
            out["blockers"].append("sheet_update requires a freshly identified existing target period and preflight")
        elif (any(not isinstance(target.get(k), str) or not target[k].strip()
                  for k in ("url", "owner", "period", "sheet", "range", "preflight_ref"))
              or any(target.get(k) != identity.get(v) for k, v in
                     (("url", "report_url"), ("owner", "owner"), ("period", "period")))):
            out["blockers"].append("sheet_update target must match authorized owner/document/period with sheet/range evidence")
        if not artifacts or any(a not in {"attainment_plan", "vehicle_plan", "marketing_plan", "drop_review"} for a in artifacts):
            out["blockers"].append("sheet_update is limited to explicitly authorized existing support sheets")
    if out["allowed_ui_write"] and not artifacts:
        out["blockers"].append("resolve the actual changed artifacts before dispatch")
    if out["allowed_ui_write"] and "report" in artifacts and request.get("resolved_profile") is not None:
        from weekly_business_contract import enforce_profile_refresh
        try:
            current = request.get("continuation", {}).get("identity", {})
            identity = dict(current, target_cutoff=request.get("target_cutoff", request.get("weekly_business_contract", {}).get("cutoff")))
            contracts = [request["weekly_business_contract"]] if request.get("weekly_business_contract") else []
            enforce_profile_refresh(request["resolved_profile"], mode=mode, identity=identity, contracts=contracts)
        except (ValueError, KeyError, TypeError) as exc:
            out["blockers"].append(str(exc))
    if "continuation" in request:
        out["continuation"] = resolve_continuation(request["continuation"])
        if out["continuation"]["status"] != "CONTINUE":
            out["blockers"].append("resolve current continuation issues; internal review is not a user approval request")
    elif out["allowed_ui_write"]:
        out["blockers"].append("continuation evidence is required for live modes; resolve current authorization/rules locally, not by routine reapproval")
    out["user_confirmation_policy"] = "no routine reapproval; current scoped evidence first; platform and new-scope boundaries retained"
    if mode == "full_week":
        if template_id == TEMPLATE_V2:
            from weekly_delivery_coverage import inventory
            contract = request.get("weekly_business_contract") or {}
            fields = contract.get("required_fields", [])
            try:
                out["delivery_inventory"] = inventory(artifacts, fields)
                out["completion_policy"] = "all delivery_inventory items require final evidence; DONE numeric queue alone is not completion"
                out["batch_api"] = {"writes": "executor.writeBatch", "readbacks": "executor.readBatch",
                                    "single_controller": True, "retry_on_unknown": False}
            except (ValueError, TypeError) as exc:
                out["blockers"].append(str(exc))
        out["execution_lanes"] = {
            "local_data": ["verify_snapshot_pair", "build_comparison_and_manifest", "freeze_author_and_sync_inputs"],
            "single_ui": ["verify_profile_period_and_absence", "freeze_copy_bootstrap", "native_copy_once_and_verify"],
            "join": "attach frozen full plan to the SAME completed-copy state before author/sync",
            "local_worker_ui_access": False,
            "status_before_join": "WAIT_FOR_DATA",
            "fallback": "if both lanes need the same UI, serialize source retrieval only; never spawn a second browser controller",
        }

    def add(role):
        cfg = policy["roles"][role]
        args = spawn_args(cfg)
        if "model" in args and args["model"] not in available:
            out["blockers"].append(f"required role unavailable: {role}/{cfg['model']}")
        out["dispatch"].append({"role": role, "model": cfg["model"],
                                "reasoning_effort": cfg["reasoning_effort"],
                                "model_policy": "inherit_current_session" if inherits_session(cfg) else "explicit_role_profile",
                                "spawn_args": args, "fork_turns": "none", "run_when": {
                                    "decision": "current unresolved decision or captured fault packet is ready",
                                    "executor": "scope resolved from current authorization/evidence and one supported ownership/binding preflight passes",
                                    "data_engineer": "bounded local inputs ready and useful parallel work exists",
                                    "independent_qa": "complete current revision and its source/readback evidence packet are ready"
                                }[role]})
        if inherits_session(cfg):
            out["dispatch"][-1]["session_metadata"] = {
                "model": request.get("current_model"),
                "reasoning_effort": request.get("current_reasoning_effort"),
                "note": "record observed runtime metadata only; unavailable fields remain null; inheritance is not an actual model ID"
            }

    if mode == "deliver_existing":
        if not request.get("has_verified_period"):
            out["blockers"].append("verify file identity/date/integrity before claiming an accepted handoff")
        out["qa_scope"] = []
        out["local_checks"] = ["file_identity", "period", "hash_or_integrity"]
        out["required_material"] = ["latest_acceptance", "exact_workbook_path"]
    else:
        if not request.get("scope_resolved", False):
            decision_cfg = policy["roles"]["decision"]
            if (not request.get("decision_requires_separate_actor", False)
                    and (inherits_session(decision_cfg)
                         or (request.get("current_model") == decision_cfg["model"]
                             and request.get("current_reasoning_effort") == decision_cfg["reasoning_effort"]))):
                out["decision_actor"] = "current_controller_before_execution"
            else:
                add("decision")
            out["blockers"].append("decision required before executing this revision")
        if request.get("independent_local_work", False):
            add("data_engineer")
        if out["allowed_ui_write"]:
            holder = request.get("ui_holder")
            if holder is None:
                holder = {}
            if not isinstance(holder, dict):
                raise ValueError("ui_holder must be an object")
            if holder.get("agent"):
                out["controller"] = holder["agent"]
                out["controller_model"] = observed_holder_metadata(holder.get("model"))
                out["controller_effort"] = observed_holder_metadata(holder.get("reasoning_effort"))
                profiles = policy["dispatch"].get("retained_controller_profiles", {})
                model_eligible = (inherits_session(policy["roles"]["executor"])
                                  or out["controller_effort"] in profiles.get(out["controller_model"], []))
                if (holder.get("authorized") is True and holder.get("binding_verified") is True
                        and model_eligible):
                    out["handoff"] = "none: retain authorized verified qualified holder"
                else:
                    out["blockers"].append("verify controller authorization/binding and applicable role policy or audit and release before further writes; do not start a competing executor")
                    out["handoff"] = "audit pending transaction; repair supported binding or make one necessary verified safe handoff; otherwise pause UI"
            else:
                add("executor")
                out["controller"] = "executor_after_one_supported_binding_preflight"
                out["handoff"] = "one attempt; actual ownership failure pauses UI dependency"
        add("independent_qa")
        out["qa_rounds_per_revision"] = 1
        out["qa_output"] = "one persisted compact result, then final response"
        out["required_material"] = {
            "full_week": ["profile", "report-contract", "frozen_batch", "operation_references"],
            "amendment": ["latest_acceptance", "current_user_scope", "changed_points_and_dependencies", "selected_operation_reference"],
            "sheet_update": ["current_user_scope", "fresh_existing_sheet_preflight", "verified_snapshot_pair", "frozen_payload", "selected_operation_reference"],
            "existing_draft": ["current_user_scope", "hash_bound_draft_preflight", "frozen_payload", "selected_operation_reference", "protected_snapshots"],
            "audit_skill": ["bounded_run_telemetry", "relevant_skill_implementation", "affected_tests"],
        }[mode]
        if mode in {"full_week", "amendment", "sheet_update", "existing_draft"}:
            out["contingency"] = dict(policy["contingency"])
            out["required_material"].append(policy["contingency"]["reference"])
    if out["blockers"]:
        out["status"] = "BLOCKED"
        out["allowed_ui_write"] = False
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, type=Path)
    args = parser.parse_args()
    try:
        request = json.loads(args.request.read_text())
        profile_path = Path(request.get("profile_path", "report-profile.json")).expanduser().resolve()
        if profile_path.is_file():
            from validate_profile import validate
            profile = json.loads(profile_path.read_text())
            errors = validate(profile)
            if errors:
                raise ValueError("; ".join(errors))
            request["resolved_profile"] = profile
        result = plan(request, json.loads(POLICY.read_text()))
    except (ValueError, OSError, TypeError, KeyError) as exc:
        print(json.dumps({"status": "INVALID", "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["status"] == "READY" else 2


if __name__ == "__main__":
    raise SystemExit(main())
