#!/usr/bin/env python3
"""Validate the mutation invariants of a live DCD weekly-report run ledger."""

import argparse
import json
import math
from datetime import date
from pathlib import Path
from urllib.parse import urldefrag
from resolve_report_period import resolve as resolve_period
from model_routing import inherits_session


SECTIONS = ["一、车源", "二、商业化", "三、今年未推广商家运营规划", "四、后链路优秀商家案例分享"]
MODEL_POLICY = Path(__file__).resolve().parents[1] / "config" / "model-routing.json"


def period_tag(raw_cutoff: str) -> str:
    cutoff = date.fromisoformat(raw_cutoff)
    return f"{cutoff.month}月W{((cutoff.day - 1) // 7) + 1}"


def canonical_url(raw: str) -> str:
    return urldefrag(raw or "")[0].rstrip("/")


def _nonblank(value):
    return isinstance(value, str) and bool(value.strip())


def _id_list(value, label, errors):
    if not isinstance(value, list):
        errors.append(f"{label} must be a list")
        return []
    if any(type(v) not in (str, int) or not str(v).strip() for v in value):
        errors.append(f"{label} contains invalid IDs")
        return []
    normalized = [str(v).strip() for v in value]
    if len(normalized) != len(set(normalized)):
        errors.append(f"{label} contains duplicate merchant IDs")
    return normalized


def validate(ledger: dict, policy=None, profile=None, *, require_profile=False) -> list[str]:
    errors: list[str] = []
    if not isinstance(ledger, dict):
        return ["ledger must be an object"]
    if require_profile:
        if not isinstance(profile, dict):
            errors.append("current live acceptance requires resolved profile; use --profile or project report-profile.json")
        else:
            from validate_profile import validate as validate_profile
            errors.extend("current acceptance profile: " + e for e in validate_profile(profile))
            if profile.get("template", {}).get("id") not in {"weekly-legacy-v1", "weekly-2026-10-v2"}:
                errors.append("current acceptance profile requires an explicit supported template.id")
    if profile is not None and not isinstance(profile, dict):
        errors.append("invalid profile object")
        profile = None
    if ledger.get("mode", "full_week") not in {"full_week", "amendment", "sheet_update", "existing_draft"}:
        errors.append("unknown live acceptance mode")
    if (profile is not None and profile.get("template", {}).get("id") == "weekly-2026-10-v2"
            and ledger.get("mode", "full_week") == "full_week"):
        from weekly_delivery_coverage import profile_inventory, validate_coverage
        manifest = ledger.get("weekly_business_manifest") or {}
        contract = manifest.get("weekly_business_contract") or {}
        try:
            required = profile_inventory(profile, ledger.get("scope_review", {}).get("authorized_destinations"),
                                         contract.get("required_fields", []))
            errors.extend(validate_coverage(ledger.get("delivery_coverage"), required,
                run_id=ledger.get("run_id"), scope_revision=ledger.get("scope_revision")))
        except (ValueError, TypeError) as exc:
            errors.append(f"delivery coverage: {exc}")
    if profile is not None:
        from weekly_business_contract import enforce_profile_refresh
        url = profile.get("documents", {}).get("weekly_report", {}).get("url")
        written_urls = {tx.get("target_url") for tx in ledger.get("paste_transactions", []) if isinstance(tx, dict)}
        if url in written_urls:
            manifest = ledger.get("weekly_business_manifest", {})
            contract = manifest.get("weekly_business_contract") if isinstance(manifest, dict) else None
            try:
                enforce_profile_refresh(profile, mode=ledger.get("mode", "full_week"),
                    identity={"owner": profile.get("subject", {}).get("owner"), "report_url": url,
                        "target_cutoff": ledger.get("cutoff_date"), "target_period": contract.get("period") if contract else ledger.get("target_heading")},
                    contracts=[contract] if contract else [])
            except (ValueError, TypeError, KeyError) as exc:
                errors.append(f"current profile final QA: {exc}")
    if "weekly_business_manifest" in ledger:
        from weekly_business_contract import validate_business_manifest
        from aeolus_date_evidence import validate_independent_paid_closeout
        try:
            validate_business_manifest(ledger["weekly_business_manifest"], observations=ledger.get("weekly_business_readbacks", {}))
            validate_independent_paid_closeout(ledger["weekly_business_manifest"]["weekly_business_contract"],
                                               ledger.get("independent_paid_closeout_date_evidence"))
        except (ValueError, TypeError, KeyError, IndexError) as exc:
            errors.append(f"weekly business final QA: {exc}")
    if not _nonblank(ledger.get("run_id")):
        errors.append("run_id is required to bind this run's browser evidence")
    raw_cutoff = ledger.get("cutoff_date", "")
    try:
        expected_tag = period_tag(raw_cutoff)
    except (TypeError, ValueError):
        expected_tag = ""
        errors.append("cutoff_date must be a valid YYYY-MM-DD date")
    target = ledger.get("target_heading", "")
    source = ledger.get("source_heading", "")
    next_history = ledger.get("next_historical_heading", "")

    if expected_tag and not target.startswith(expected_tag + "-"):
        errors.append(f"target heading must start with dynamic tag {expected_tag}-")
    if expected_tag and target != resolve_period(date.fromisoformat(raw_cutoff))["target_heading"]:
        errors.append("target heading must match computed cutoff, month length and time progress")
    if ledger.get("toc_before", [])[:2] != [source, next_history]:
        errors.append("toc_before must begin [source_heading, next_historical_heading]")
    if ledger.get("toc_after", [])[:3] != [target, source, next_history]:
        errors.append("toc_after must begin [target_heading, source_heading, next_historical_heading]")
    if ledger.get("target_heading_count") != 1:
        errors.append("target heading count must equal 1")
    if ledger.get("source_unchanged") is not True:
        errors.append("source week must remain unchanged")

    section_counts = ledger.get("section_counts", {})
    for section in SECTIONS:
        if section_counts.get(section) != 1:
            errors.append(f"section count must equal 1: {section}")

    transactions = ledger.get("paste_transactions")
    if not isinstance(transactions, list) or not transactions:
        errors.append("paste_transactions must contain the actual nonempty full-week write record")
        transactions = []
    scope = ledger.get("scope_review")
    if not isinstance(scope, dict):
        scope = {}
    if not _nonblank(scope.get("authorization_ref")):
        errors.append("scope_review requires actual authorization_ref")
    allowed = _id_list(scope.get("authorized_destinations"), "scope_review.authorized_destinations", errors)
    actual = _id_list(scope.get("actual_destinations"), "scope_review.actual_destinations", errors)
    if not allowed or not actual or not set(actual).issubset(allowed):
        errors.append("actual destinations must be nonempty and within authorized destinations")
    created = _id_list(scope.get("actual_created_worksheets"), "scope_review.actual_created_worksheets", errors)
    if created:
        explicitly_allowed = scope.get("authorized_new_worksheets", [])
        if (not isinstance(explicitly_allowed, list) or not set(created).issubset(explicitly_allowed)
                or not _nonblank(scope.get("new_worksheet_user_request_ref"))):
            errors.append("unrequested worksheet creation is forbidden")
    for index, tx in enumerate(transactions, start=1):
        label = f"paste transaction {index}"
        if not isinstance(tx, dict):
            errors.append(f"{label}: must be an object")
            continue
        if any(not _nonblank(tx.get(k)) for k in ("active_title", "target_title", "active_url", "target_url")):
            errors.append(f"{label}: actual foreground and target identities are required")
            continue
        if canonical_url(tx["target_url"]) not in {canonical_url(url) for url in actual}:
            errors.append(f"{label}: target is absent from scope_review.actual_destinations")
        if tx.get("active_title") != tx.get("target_title"):
            errors.append(f"{label}: foreground title does not match target title")
        if canonical_url(tx.get("active_url", "")) != canonical_url(tx.get("target_url", "")):
            errors.append(f"{label}: foreground URL does not match target URL")
        if not tx.get("anchor"):
            errors.append(f"{label}: exact anchor/range is missing")
        if not tx.get("payload_fingerprint"):
            errors.append(f"{label}: payload fingerprint is missing")
        attempts = tx.get("attempts", 0)
        if type(attempts) is not int or attempts < 1:
            errors.append(f"{label}: paste was not attempted")
        elif attempts > 1 and not (
            tx.get("audit_before_retry") is True
            and tx.get("fingerprint_absent_everywhere_before_retry") is True
        ):
            errors.append(f"{label}: retry occurred without a completed fingerprint audit")
        if tx.get("effect_verified") is not True:
            errors.append(f"{label}: expected effect is not verified")
        if tx.get("forbidden_fingerprint_count") != 0:
            errors.append(f"{label}: payload fingerprint exists in a forbidden destination")

    current = ledger.get("current_block", {})
    if current.get("stale_dynamic_count") != 0:
        errors.append("current block still contains stale dynamic values")
    if current.get("duplicate_dynamic_count") != 0:
        errors.append("current block still contains duplicate dynamic content")
    if current.get("support_payload_fingerprint_count") != 0:
        errors.append("current block contains a supporting-sheet payload fingerprint")

    support = ledger.get("support_sync", {})
    if support.get("duplicate_merchant_ids", []) != []:
        errors.append("supporting sheets contain duplicate merchant IDs from this run")
    if support.get("first_last_ids_verified") is not True:
        errors.append("supporting-sheet first/last IDs are not verified")

    action = ledger.get("action_reconciliation", {})

    required_action_lists = [
        "latest_dropped_ids",
        "historical_recovery_open_ids",
        "recovery_required_ids",
        "report_recovery_ids",
        "sheet_recovery_ids",
    ]
    action_lists: dict[str, list] = {}
    for field in required_action_lists:
        value = action.get(field)
        if not isinstance(value, list):
            errors.append(f"action_reconciliation.{field} must be a list")
            action_lists[field] = []
            continue
        action_lists[field] = _id_list(value, f"action_reconciliation.{field}", errors)

    latest_dropped = set(action_lists["latest_dropped_ids"])
    historical_open = set(action_lists["historical_recovery_open_ids"])
    recovery_required = set(action_lists["recovery_required_ids"])
    report_recovery = set(action_lists["report_recovery_ids"])
    sheet_recovery = set(action_lists["sheet_recovery_ids"])
    excluded = set()
    if "canonical_action_plan" in action:
        from weekly_business_contract import validate_action_plan
        try:
            plan = validate_action_plan(action["canonical_action_plan"])
            if plan["cutoff"] != ledger.get("cutoff_date") or plan["owner"] != ledger.get("owner"):
                raise ValueError("action plan must match ledger owner/cutoff")
            excluded = {str(row["merchant_id"]) for row in plan["exclusions"]}
            if any(excluded & set(values) for name, values in action_lists.items() if name not in {"latest_dropped_ids", "historical_recovery_open_ids"}):
                raise ValueError("explicitly deleted merchant restored in a destination plan")
            if action.get("vehicle_totals") != plan["totals"]:
                raise ValueError("vehicle totals must be derived from final merchant-ID plan")
        except (ValueError, TypeError, KeyError) as exc:
            errors.append(str(exc))
    upstream_recovery = (latest_dropped | historical_open) - excluded
    if not upstream_recovery.issubset(recovery_required):
        errors.append("latest dropped and historical open recovery merchants must be included in recovery_required_ids")
    if not recovery_required.issubset(report_recovery):
        errors.append("recovery_required_ids are not fully covered by report_recovery_ids")
    if not recovery_required.issubset(sheet_recovery):
        errors.append("recovery_required_ids are not fully covered by sheet_recovery_ids")

    recovery = recovery_required
    canonical = set(_id_list(action.get("canonical_promotion_ids"), "canonical_promotion_ids", errors))
    report_ids = set(_id_list(action.get("report_promotion_ids"), "report_promotion_ids", errors))
    sheet_ids = set(_id_list(action.get("sheet_promotion_ids"), "sheet_promotion_ids", errors))
    if not recovery.issubset(canonical):
        errors.append("mandatory recovery merchants are absent from the canonical promotion plan")
    if report_ids != canonical:
        errors.append("report promotion merchant set does not match the canonical promotion plan")
    if sheet_ids != canonical:
        errors.append("planning-sheet promotion merchant set does not match the canonical promotion plan")
    report_amounts = {str(key): value for key, value in action.get("report_amount_by_id", {}).items()}
    sheet_amounts = {str(key): value for key, value in action.get("sheet_amount_by_id", {}).items()}
    if report_amounts != sheet_amounts:
        errors.append("report and planning-sheet promotion amount maps differ")
    if set(report_amounts) != canonical:
        errors.append("promotion amount map does not cover the canonical promotion merchant set")
    if action.get("displayed_merchant_count") != len(canonical):
        errors.append("displayed promotion merchant count does not equal the unique canonical count")
    try:
        if any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in report_amounts.values()):
            raise TypeError("invalid planned amount")
        expected_total = sum(report_amounts.values())
    except TypeError:
        expected_total = None
        errors.append("promotion amounts must be numeric")
    if expected_total is not None and action.get("displayed_total") != expected_total:
        errors.append("displayed promotion total does not equal the merchant amount sum")
    if action.get("missing_amount_ids", []) != []:
        errors.append("mandatory promotion merchants still have missing amounts")

    if ledger.get("section_four_written") is not False:
        errors.append("section 4 must remain user-owned and unwritten")
    if ledger.get("saved_current") is not True:
        errors.append("saved/current signal is missing")
    actors = ledger.get("execution_actors", {})
    if not isinstance(actors, dict):
        actors = {}
    authors = _id_list(actors.get("executor_ids"), "execution_actors.executor_ids", errors)
    decisions = _id_list(actors.get("decision_ids"), "execution_actors.decision_ids", errors)
    qa = ledger.get("independent_qa", {})
    if not isinstance(qa, dict):
        qa = {}
    if not authors or not _nonblank(qa.get("agent_id")) or qa.get("agent_id") in authors + decisions:
        errors.append("independent QA must be distinct from every executor and decision actor")
    if qa.get("status") != "PASS":
        errors.append("independent QA requires PASS for this revision")
    role = (policy if policy is not None else json.loads(MODEL_POLICY.read_text()))["roles"]["independent_qa"]
    if inherits_session(role):
        args = qa.get("spawn_args")
        if (qa.get("model_policy") != "inherit_current_session" or not isinstance(args, dict)
                or args.get("fork_turns") != "none"
                or any(key in args for key in ("model", "reasoning_effort"))):
            errors.append("independent QA must evidence bounded session inheritance with model/effort omitted from actual spawn args")
        metadata_status = qa.get("model_metadata_status")
        if metadata_status == "unavailable":
            if any(qa.get(key) is not None for key in ("model", "reasoning_effort")):
                errors.append("QA unavailable model metadata must remain null, not a guessed identity")
        elif metadata_status == "observed":
            observed = [qa.get(key) for key in ("model", "reasoning_effort") if qa.get(key) is not None]
            if (not observed or any(not _nonblank(value) or value == "inherit" for value in observed)
                    or not _nonblank(qa.get("model_metadata_ref"))):
                errors.append("QA observed model/effort require actual metadata and its evidence reference")
        else:
            errors.append("QA must distinguish observed model metadata from unavailable inheritance metadata")
    elif (qa.get("model"), qa.get("reasoning_effort")) != (role["model"], role["reasoning_effort"]):
        errors.append("independent QA does not match the explicit configured model/effort")
    if any(not _nonblank(qa.get(k)) for k in ("dispatch_ref", "evidence_ref", "scope_revision")):
        errors.append("independent QA requires dispatch/evidence references and scope_revision")
    if not _nonblank(ledger.get("scope_revision")) or qa.get("scope_revision") != ledger.get("scope_revision"):
        errors.append("independent QA revision does not match this ledger")
    return errors


def good_fixture() -> dict:
    target = "8月W4-时间进度:90.3%（28/31）"
    source = "8月W3-时间进度:68%（21/31）"
    next_history = "8月W2-时间进度:45%（14/31）"
    return {
        "run_id": "synthetic-run",
        "cutoff_date": "2026-08-28",
        "target_heading": target,
        "source_heading": source,
        "next_historical_heading": next_history,
        "toc_before": [source, next_history],
        "toc_after": [target, source, next_history],
        "target_heading_count": 1,
        "source_unchanged": True,
        "section_counts": {section: 1 for section in SECTIONS},
        "paste_transactions": [{
            "target_title": "示例区域掉签商家复盘",
            "active_title": "示例区域掉签商家复盘",
            "target_url": "https://example.invalid/wiki/drop-review",
            "active_url": "https://example.invalid/wiki/drop-review#A201",
            "anchor": "A201:I203",
            "payload_fingerprint": "first-id|last-id|3|8月W4回捞跟进",
            "attempts": 1,
            "effect_verified": True,
            "forbidden_fingerprint_count": 0,
        }],
        "current_block": {
            "stale_dynamic_count": 0,
            "duplicate_dynamic_count": 0,
            "support_payload_fingerprint_count": 0,
        },
        "support_sync": {"duplicate_merchant_ids": [], "first_last_ids_verified": True},
        "action_reconciliation": {
            "latest_dropped_ids": [],
            "historical_recovery_open_ids": [],
            "recovery_required_ids": ["r1"],
            "report_recovery_ids": ["r1"],
            "sheet_recovery_ids": ["r1"],
            "canonical_promotion_ids": ["r1", "p1"],
            "report_promotion_ids": ["r1", "p1"],
            "sheet_promotion_ids": ["r1", "p1"],
            "report_amount_by_id": {"r1": 2800, "p1": 5280},
            "sheet_amount_by_id": {"r1": 2800, "p1": 5280},
            "displayed_merchant_count": 2,
            "displayed_total": 8080,
            "missing_amount_ids": [],
        },
        "section_four_written": False,
        "saved_current": True,
        "scope_revision": "synthetic-revision-1",
        "scope_review": {"authorization_ref": "synthetic-user:full-week", "authorized_destinations": ["https://example.invalid/wiki/drop-review"],
                         "actual_destinations": ["https://example.invalid/wiki/drop-review"], "actual_created_worksheets": []},
        "execution_actors": {"executor_ids": ["synthetic-executor"], "decision_ids": []},
        "independent_qa": {"agent_id": "synthetic-reviewer", "model_policy": "inherit_current_session",
                           "spawn_args": {"fork_turns": "none"}, "model": None, "reasoning_effort": None,
                           "model_metadata_status": "unavailable", "status": "PASS",
                           "dispatch_ref": "synthetic-dispatch:qa", "evidence_ref": "synthetic-result:qa", "scope_revision": "synthetic-revision-1"},
    }


def self_test() -> None:
    base = good_fixture()
    if validate(base):
        raise AssertionError(f"good fixture failed: {validate(base)}")

    cases = []
    wrong_order = json.loads(json.dumps(base))
    wrong_order["toc_after"] = [base["source_heading"], base["target_heading"], base["next_historical_heading"]]
    cases.append(("wrong TOC order", wrong_order, "toc_after"))

    wrong_foreground = json.loads(json.dumps(base))
    wrong_foreground["paste_transactions"][0]["active_title"] = "示例区域新周报 示例负责人"
    cases.append(("wrong foreground", wrong_foreground, "foreground title"))

    unsafe_retry = json.loads(json.dumps(base))
    unsafe_retry["paste_transactions"][0]["attempts"] = 2
    cases.append(("unsafe retry", unsafe_retry, "retry occurred"))

    residue = json.loads(json.dumps(base))
    residue["current_block"]["support_payload_fingerprint_count"] = 1
    cases.append(("cross-document residue", residue, "supporting-sheet payload"))

    wrong_week = json.loads(json.dumps(base))
    wrong_week["target_heading"] = "8月W3-时间进度:90%（28/31）"
    wrong_week["toc_after"][0] = wrong_week["target_heading"]
    cases.append(("hard-coded week", wrong_week, "dynamic tag"))

    duplicate_ids = json.loads(json.dumps(base))
    duplicate_ids["support_sync"]["duplicate_merchant_ids"] = ["123"]
    cases.append(("duplicate merchant", duplicate_ids, "duplicate merchant IDs"))

    section_four = json.loads(json.dumps(base))
    section_four["section_four_written"] = True
    cases.append(("section 4 write", section_four, "section 4"))

    missing_recovery = json.loads(json.dumps(base))
    missing_recovery["action_reconciliation"]["canonical_promotion_ids"] = ["p1"]
    missing_recovery["action_reconciliation"]["report_promotion_ids"] = ["p1"]
    missing_recovery["action_reconciliation"]["sheet_promotion_ids"] = ["p1"]
    missing_recovery["action_reconciliation"]["report_amount_by_id"] = {"p1": 5280}
    missing_recovery["action_reconciliation"]["sheet_amount_by_id"] = {"p1": 5280}
    missing_recovery["action_reconciliation"]["displayed_merchant_count"] = 1
    missing_recovery["action_reconciliation"]["displayed_total"] = 5280
    cases.append(("missing mandatory recovery", missing_recovery, "mandatory recovery merchants"))

    latest_dropped_omitted = json.loads(json.dumps(base))
    latest_dropped_omitted["action_reconciliation"]["latest_dropped_ids"] = ["d1"]
    cases.append(("latest dropped omitted from recovery", latest_dropped_omitted, "latest dropped and historical open recovery merchants"))

    historical_recovery_omitted = json.loads(json.dumps(base))
    historical_recovery_omitted["action_reconciliation"]["historical_recovery_open_ids"] = ["h1"]
    cases.append(("historical recovery omitted", historical_recovery_omitted, "latest dropped and historical open recovery merchants"))

    report_recovery_omitted = json.loads(json.dumps(base))
    report_recovery_omitted["action_reconciliation"]["report_recovery_ids"] = []
    cases.append(("report recovery omitted", report_recovery_omitted, "recovery_required_ids are not fully covered by report_recovery_ids"))

    sheet_recovery_omitted = json.loads(json.dumps(base))
    sheet_recovery_omitted["action_reconciliation"]["sheet_recovery_ids"] = []
    cases.append(("sheet recovery omitted", sheet_recovery_omitted, "recovery_required_ids are not fully covered by sheet_recovery_ids"))

    explicit_empty = json.loads(json.dumps(base))
    explicit_empty["action_reconciliation"]["recovery_required_ids"] = []
    explicit_empty["action_reconciliation"]["report_recovery_ids"] = []
    explicit_empty["action_reconciliation"]["sheet_recovery_ids"] = []
    explicit_empty["action_reconciliation"]["canonical_promotion_ids"] = ["p1"]
    explicit_empty["action_reconciliation"]["report_promotion_ids"] = ["p1"]
    explicit_empty["action_reconciliation"]["sheet_promotion_ids"] = ["p1"]
    explicit_empty["action_reconciliation"]["report_amount_by_id"] = {"p1": 5280}
    explicit_empty["action_reconciliation"]["sheet_amount_by_id"] = {"p1": 5280}
    explicit_empty["action_reconciliation"]["displayed_merchant_count"] = 1
    explicit_empty["action_reconciliation"]["displayed_total"] = 5280
    if validate(explicit_empty):
        raise AssertionError(f"explicit empty recovery lists failed: {validate(explicit_empty)}")

    missing_new_field = json.loads(json.dumps(base))
    del missing_new_field["action_reconciliation"]["latest_dropped_ids"]
    cases.append(("missing required recovery input", missing_new_field, "action_reconciliation.latest_dropped_ids must be a list"))

    non_list_new_field = json.loads(json.dumps(base))
    non_list_new_field["action_reconciliation"]["report_recovery_ids"] = None
    cases.append(("non-list recovery input", non_list_new_field, "action_reconciliation.report_recovery_ids must be a list"))

    duplicate_new_field = json.loads(json.dumps(base))
    duplicate_new_field["action_reconciliation"]["latest_dropped_ids"] = ["1", 1]
    cases.append(("duplicate recovery input", duplicate_new_field, "action_reconciliation.latest_dropped_ids contains duplicate merchant IDs"))

    null_recovery_required = json.loads(json.dumps(base))
    null_recovery_required["action_reconciliation"]["recovery_required_ids"] = None
    cases.append(("null recovery required input", null_recovery_required, "action_reconciliation.recovery_required_ids must be a list"))

    scalar_recovery_required = json.loads(json.dumps(base))
    scalar_recovery_required["action_reconciliation"]["recovery_required_ids"] = 123
    cases.append(("scalar recovery required input", scalar_recovery_required, "action_reconciliation.recovery_required_ids must be a list"))

    for name, fixture, expected_fragment in cases:
        actual = validate(fixture)
        if not any(expected_fragment in error for error in actual):
            raise AssertionError(f"{name}: expected {expected_fragment!r}, got {actual}")
    print(f"{len(cases) + 1} live-run ledger cases passed")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("ledger", nargs="?", help="Path to a JSON ledger")
    parser.add_argument("--browser-session-ledger", help="Required for new live runs; path to the recorded browser lifecycle ledger")
    parser.add_argument("--legacy-check", action="store_true", help="Diagnostic only; never a current live acceptance")
    parser.add_argument("--profile", type=Path, help="Explicit current recipient profile; otherwise project report-profile.json")
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if not args.ledger:
        parser.error("ledger path is required unless --self-test is used")
    if not args.browser_session_ledger and not args.legacy_check:
        parser.error("current acceptance requires --browser-session-ledger; legacy diagnostic checks are not live acceptance")
    ledger = json.loads(Path(args.ledger).read_text(encoding="utf-8"))
    profile_path = args.profile or Path.cwd() / "report-profile.json"
    profile = json.loads(profile_path.read_text(encoding="utf-8")) if profile_path.is_file() and not args.legacy_check else None
    errors = validate(ledger, profile=profile, require_profile=not args.legacy_check)
    if args.browser_session_ledger:
        from validate_browser_session_ledger import Ledger, LedgerError, canonical as browser_canonical
        try:
            session = json.loads(Path(args.browser_session_ledger).read_text(encoding="utf-8"))
            if not isinstance(session, dict) or session.get("state") != "VERIFIED" or not session.get("events"):
                errors.append("browser session must be a nonempty VERIFIED ledger")
            else:
                browser_state = Ledger()
                browser_state.process(session)
                if any(session.get(k) != ledger.get(k) for k in ("run_id", "scope_revision")):
                    errors.append("browser lifecycle run/revision differs from final ledger")
                if (profile is not None and profile.get("template", {}).get("id") == "weekly-2026-10-v2"
                        and ledger.get("mode", "full_week") == "full_week"):
                    from weekly_delivery_coverage import profile_inventory, validate_lifecycle_coverage
                    contract = ledger.get("weekly_business_manifest", {}).get("weekly_business_contract", {})
                    required = profile_inventory(profile, ledger.get("scope_review", {}).get("authorized_destinations"), contract.get("required_fields", []))
                    errors.extend(validate_lifecycle_coverage(ledger.get("delivery_coverage"), required, profile, session, browser_state))
                for tx in ledger.get("paste_transactions", []):
                    if isinstance(tx, dict) and _nonblank(tx.get("target_url")):
                        doc = browser_canonical(tx["target_url"])
                        if not browser_state.dirty.get(doc):
                            errors.append("browser lifecycle has no verified mutation/readback for a written document")
        except (LedgerError, ValueError, TypeError, OSError) as exc:
            errors.append(f"browser lifecycle: {exc}")
    if errors:
        for error in errors:
            print(f"ERROR: {error}")
        raise SystemExit(1)
    print("Supplied live-run and browser ledgers are consistent; verify actual evidence separately" if args.browser_session_ledger and not args.legacy_check else "Diagnostic field checks passed; NOT live acceptance")


if __name__ == "__main__":
    main()
