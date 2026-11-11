#!/usr/bin/env python3
"""Classify weekly-run decisions; evidence assertions are not platform permissions.

Called by plan_weekly_run. No UI, model dispatch, automatic reply, or fact lookup.
"""
import math

KINDS = {
    "routine_step", "configuration", "planned_quantity", "planned_amount",
    "dropdown_classification", "actual_fact", "technical_fault", "authentication",
    "platform_permission", "scope_expansion", "destructive_restore",
}
USER_ONLY = {"authentication", "platform_permission", "scope_expansion", "destructive_restore"}
SOURCES = {"profile", "standing_user_rule", "current_user_instruction", "observed_source"}
BASIS = {
    "configuration": "configuration", "planned_quantity": "plan",
    "planned_amount": "plan", "dropdown_classification": "user_classification",
    "actual_fact": "observed_fact",
}


def nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def scoped_profile_rules(profile, identity):
    """Never carry a person's standing rules to another owner/document.

    Null is the portable default. A scoped record remains a user-policy source,
    not a source for actual revenue, observed payment or merchant commitment.
    """
    if not isinstance(profile, dict) or not isinstance(identity, dict):
        raise ValueError("profile and identity must be objects")
    if not all(nonblank(identity.get(k)) for k in ("owner", "report_url")):
        raise ValueError("standing rules require a resolved owner and document")
    rules = profile.get("automation_rules")
    if rules is None:
        return {}
    if not isinstance(rules, dict) or not isinstance(rules.get("scope"), dict):
        raise ValueError("automation_rules requires a scoped object or null")
    if any(rules["scope"].get(k) != identity.get(k) for k in ("owner", "report_url")):
        return {}
    if rules["scope"].get("period") not in (None, identity.get("period")):
        return {}
    if not nonblank(rules.get("evidence_ref")) or not isinstance(rules.get("values"), dict):
        raise ValueError("automation_rules requires evidence_ref and values")
    return rules


def resolve_continuation(packet):
    """Return actions for the CURRENT scope, never re-open a historical wait by name.

    The caller must collect actual evidence and pass every unresolved issue. A
    stale wait file is an audit reference, not a permission/decision source.
    """
    if not isinstance(packet, dict):
        raise ValueError("continuation must be an object")
    identity = packet.get("identity")
    if not isinstance(identity, dict) or not all(nonblank(identity.get(k)) for k in ("owner", "report_url", "period")):
        raise ValueError("continuation.identity requires owner, report_url and period")
    if type(packet.get("workflow_authorized")) is not bool:
        raise ValueError("continuation.workflow_authorized must be boolean")
    authorized = packet["workflow_authorized"]
    if authorized and not nonblank(packet.get("authorization_ref")):
        raise ValueError("authorized workflow requires the actual user request reference")
    issues = packet.get("issues")
    if not isinstance(issues, list):
        raise ValueError("continuation.issues must list all current unresolved issues")
    result = {"advisory_only": True, "resolved": [], "internal_review": [], "user_action": []}
    seen = set()
    for issue in issues:
        if not isinstance(issue, dict) or not nonblank(issue.get("id")) or issue["id"] in seen:
            raise ValueError("issue ids must be unique nonblank strings")
        seen.add(issue["id"])
        kind = issue.get("kind")
        if kind not in KINDS:
            raise ValueError(f"unknown issue kind: {kind}")
        item = {"id": issue["id"], "kind": kind}
        if not authorized or kind in USER_ONLY:
            item["reason"] = "workflow_not_authorized" if not authorized else kind
            result["user_action"].append(item)
            continue
        if kind == "routine_step":
            item.update(action="continue_in_authorized_scope", evidence_ref=packet["authorization_ref"])
            result["resolved"].append(item)
            continue
        if kind == "technical_fault":
            item["reason"] = "audit_and_bounded_recovery_inside_existing_authority"
            result["internal_review"].append(item)
            continue
        evidence = issue.get("resolution")
        if evidence is None:
            # Missing facts/config first get a bounded source lookup, not an
            # immediate question or a made-up default. Exhaustion is explicit.
            if issue.get("bounded_lookup_exhausted") is True:
                item["reason"] = "missing_fact_or_business_rule_after_lookup"
                result["user_action"].append(item)
            else:
                item["reason"] = "resolve_from_current_request_profile_or_source_once"
                result["internal_review"].append(item)
            continue
        if not isinstance(evidence, dict):
            raise ValueError("issue.resolution must be an object")
        source, scope = evidence.get("source"), evidence.get("scope")
        if source not in SOURCES or not nonblank(evidence.get("evidence_ref")):
            raise ValueError("resolution requires supported source and actual evidence reference")
        value = evidence.get("value")
        if value is None or (isinstance(value, str) and not value.strip()) or isinstance(value, (dict, list)):
            raise ValueError("resolution requires an explicit non-missing value")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("resolution requires a finite value")
        if kind in {"planned_amount", "planned_quantity"} and (type(value) not in (int, float) or value < 0):
            raise ValueError("resolved planned amount/quantity must be a nonnegative number, not a boolean or a rule name")
        if kind == "dropdown_classification" and not nonblank(value):
            raise ValueError("dropdown classification requires the exact nonblank option")
        if not isinstance(scope, dict) or any(scope.get(k) != identity[k] for k in ("owner", "report_url")):
            raise ValueError("resolution owner/document differs from current scope")
        if source in {"current_user_instruction", "observed_source"}:
            if scope.get("period") != identity["period"]:
                raise ValueError("current evidence period differs from current scope")
        elif scope.get("period") not in (None, identity["period"]):
            raise ValueError("standing rule is scoped to a different period")
        if evidence.get("basis") != BASIS[kind]:
            raise ValueError("resolution basis does not match the field semantics")
        if kind == "actual_fact" and source != "observed_source":
            raise ValueError("a standing rule, generic confirmation or plan cannot prove an actual fact")
        if kind == "dropdown_classification" and source not in {"standing_user_rule", "current_user_instruction", "profile"}:
            raise ValueError("user classification needs a scoped user rule, not inferred zero stock")
        item.update(action="continue_from_evidence", resolution=evidence)
        result["resolved"].append(item)
    if not authorized and not issues:
        result["user_action"].append({"id": "workflow_authority", "reason": "workflow_not_authorized"})
    result["status"] = ("NEEDS_USER_ACTION" if result["user_action"] else
                        "INTERNAL_REVIEW" if result["internal_review"] else "CONTINUE")
    result["questions_required"] = bool(result["user_action"])
    result["historical_wait_files_are_authority"] = False
    return result
