"""Complete delivery inventory, distinct from the write queue and UI ownership.

The planner emits this inventory before execution. Final acceptance requires
saved/reloaded evidence for every item, including work outside the numeric queue.
References are assertions to be independently reviewed, not proof of live truth.
"""
from datetime import datetime
from urllib.parse import urlsplit

SCHEMA = "weekly-delivery-coverage.v1"
REPORT = (
    "week_identity", "vehicle_progress", "vehicle_prose", "recovery_table",
    "drop_table", "inventory_decline_table", "annual_table", "vehicle_next_plan",
    "commercial_consumption", "commercial_monthly", "commercial_prose",
    "native_dropdowns", "native_formulas", "layout_and_surplus_rows",
    "protected_targets_history_and_post_link",
)
SUPPORT = {
    "vehicle_plan": ("values", "owner_and_period", "native_formulas_and_layout"),
    "marketing_plan": ("values", "owner_and_period", "native_formulas_and_layout"),
    "drop_review": ("drop_causes", "decline_plans", "native_dropdowns", "merchant_tag_archive", "protected_other_owners"),
}


def inventory(artifacts, required_fields=()):
    if not isinstance(artifacts, list) or not artifacts or len(artifacts) != len(set(artifacts)):
        raise ValueError("delivery artifacts must be a nonempty unique list")
    if any(a not in {"report", "attainment_plan", *SUPPORT} for a in artifacts):
        raise ValueError("unknown delivery artifact: resolve its actual output before execution")
    if not isinstance(required_fields, (list, tuple)) or set(required_fields) - {"daily_vehicle", "independent_paid"}:
        raise ValueError("unknown source-backed delivery field")
    expanded = set(artifacts)
    if "attainment_plan" in expanded:
        expanded.remove("attainment_plan")
        expanded.update(("vehicle_plan", "marketing_plan"))
    items = []
    for artifact in sorted(expanded):
        facets = list(REPORT if artifact == "report" else SUPPORT[artifact])
        if artifact == "report":
            if "daily_vehicle" in required_fields:
                facets.append("daily_vehicle")
            if "independent_paid" in required_fields:
                facets.extend(("independent_summary", "independent_merchant_details", "independent_prose_and_dates"))
        for facet in facets:
            items.append({"key": f"{artifact}.{facet}", "artifact": artifact,
                          "acceptance": "saved_reload_readback" if facet != "merchant_tag_archive" else "persisted_archive"})
    return items


def profile_inventory(profile, authorized_destinations, required_fields=()):
    """Do not infer authorization merely because a URL appears in the profile."""
    if not isinstance(authorized_destinations, list):
        raise ValueError("authorized_destinations must be the current scope's URL list")
    docs = profile.get("documents", {})
    def document_url(url):
        parts = urlsplit(url)
        return parts.scheme, parts.netloc, parts.path.rstrip("/")
    authorized = {document_url(url) for url in authorized_destinations if isinstance(url, str) and url}
    artifacts = []
    for document, artifact in (("weekly_report", "report"), ("attainment_plan", "attainment_plan"), ("drop_review", "drop_review")):
        url = docs.get(document, {}).get("url")
        if url and document_url(url) in authorized:
            artifacts.append(artifact)
    return inventory(artifacts, required_fields)


def _time(value):
    if not isinstance(value, str):
        raise ValueError("timestamp must be ISO text")
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must carry timezone")
    return parsed


def validate_coverage(packet, required, *, run_id, scope_revision):
    """Return all gaps together; numeric DONE alone can never satisfy them."""
    errors = []
    if not isinstance(packet, dict) or packet.get("schema") != SCHEMA:
        return ["complete delivery coverage is missing; a DONE write queue is not whole-week acceptance"]
    if packet.get("run_id") != run_id or packet.get("scope_revision") != scope_revision:
        errors.append("delivery coverage belongs to another run or revision")
    entries = packet.get("items")
    if not isinstance(entries, list) or any(not isinstance(x, dict) for x in entries):
        return errors + ["delivery coverage items must be an observation list"]
    keys = [x.get("key") for x in entries]
    if any(not isinstance(k, str) for k in keys) or len(keys) != len(set(keys)):
        return errors + ["delivery coverage keys must be unique strings"]
    by_key = {x["key"]: x for x in entries}
    expected = {x["key"] for x in required}
    if set(keys) - expected:
        errors.append("delivery coverage contains out-of-scope items: " + ", ".join(sorted(set(keys) - expected)))
    for item in required:
        key = item["key"]
        observed = by_key.get(key)
        if observed is None:
            errors.append(f"missing delivery readback: {key}")
            continue
        if observed.get("status") != "PASS":
            errors.append(f"delivery item not accepted: {key}")
        if type(observed.get("artifact_revision")) is not int or observed["artifact_revision"] <= 0:
            errors.append(f"{key}: missing positive artifact_revision")
        for field in ("evidence_ref",):
            if not isinstance(observed.get(field), str) or not observed[field].strip():
                errors.append(f"{key}: missing {field}")
        if observed.get("scope_revision") != scope_revision:
            errors.append(f"{key}: stale scope revision")
        if item["acceptance"] == "persisted_archive":
            sha = observed.get("sha256", "")
            if not isinstance(sha, str) or len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
                errors.append(f"{key}: archive SHA256 missing")
            continue
        for field in ("save_ref", "reload_ref"):
            if not isinstance(observed.get(field), str) or not observed[field].strip():
                errors.append(f"{key}: missing {field}")
        try:
            saved, reloaded, read = [_time(observed.get(f)) for f in ("saved_at", "reloaded_at", "readback_at")]
            if not saved <= reloaded <= read:
                errors.append(f"{key}: readback must follow this artifact's save and reload")
        except (ValueError, TypeError):
            errors.append(f"{key}: invalid saved/reloaded/readback timestamps")
    # Same artifact/revision must share a stable final reload; unrelated artifacts
    # may save independently. A changed artifact cannot mix old and new PASSes.
    for artifact in {x["artifact"] for x in required}:
        group = [by_key[x["key"]] for x in required if x["artifact"] == artifact
                 and x["acceptance"] == "saved_reload_readback" and x["key"] in by_key]
        for field in ("artifact_revision", "reload_ref", "reloaded_at"):
            if len({str(x.get(field)) for x in group}) > 1:
                errors.append(f"{artifact}: mixed final {field}")
    return errors


def validate_lifecycle_coverage(packet, required, profile, session, browser):
    """Cross-bind current coverage to the already validated lifecycle events.

    Revision is the local lifecycle's monotonic artifact revision, not an
    invented native Feishu revision API. Each read event explicitly enumerates
    the delivery keys actually covered by its recorded tool observation.
    """
    if not isinstance(packet, dict):
        return ["delivery coverage missing for lifecycle cross-check"]
    bindings = packet.get("artifact_bindings")
    if not isinstance(bindings, dict):
        return ["delivery coverage artifact_bindings missing"]
    from validate_browser_session_ledger import canonical
    events = {e["event_id"]: e for e in session["events"]}
    processed = {e["event_id"]: e for e in browser.events}
    order = {e["event_id"]: i for i, e in enumerate(session["events"])}
    docs = profile.get("documents", {})
    document_for = {"report": "weekly_report", "vehicle_plan": "attainment_plan",
                    "marketing_plan": "attainment_plan", "drop_review": "drop_review"}
    items = {x["key"]: x for x in packet.get("items", []) if isinstance(x, dict) and isinstance(x.get("key"), str)}
    errors = []
    for required_item in required:
        key, artifact = required_item["key"], required_item["artifact"]
        item, binding = items.get(key, {}), bindings.get(artifact, {})
        if required_item["acceptance"] == "persisted_archive":
            continue
        try:
            if not isinstance(binding, dict):
                raise ValueError("invalid artifact binding")
            doc = canonical(binding.get("document_url", ""))
            configured = docs.get(document_for[artifact], {}).get("url", "")
            if not configured or doc != canonical(configured):
                raise ValueError("document differs from authorized profile artifact")
            name, revision = binding.get("artifact"), binding.get("revision")
            if type(revision) is not int or revision <= 0 or not isinstance(name, str) or not name:
                raise ValueError("invalid lifecycle artifact/revision")
            if item.get("artifact_revision") != revision:
                raise ValueError("readback item revision differs from lifecycle binding")
            for states in (browser.dirty, browser.committed, browser.reloaded, browser.readbacks):
                if states.get(doc, {}).get(name) != revision:
                    raise ValueError("coverage is not the current saved/reloaded/readback artifact revision")
            commit_id, reload_id, read_id = binding.get("save_event_id"), binding.get("reload_event_id"), item.get("readback_event_id")
            commit, reload, read = events[commit_id], events[reload_id], events[read_id]
            if (commit.get("kind"), reload.get("kind"), read.get("kind")) != ("commit", "reload", "read"):
                raise ValueError("incorrect lifecycle event kinds")
            if not order[commit_id] < order[reload_id] < order[read_id]:
                raise ValueError("lifecycle read must follow save/reload")
            for event in (commit, reload, read):
                if browser.tabs[event["tab_id"]]["document"] != doc:
                    raise ValueError("lifecycle event belongs to another document")
            if processed[commit_id].get("detail", {}).get("committed_revisions", {}).get(name) != revision:
                raise ValueError("save event belongs to another revision")
            for event in (reload, read):
                if event.get("artifact") != name or event.get("revision") != revision:
                    raise ValueError("reload/read event belongs to another artifact revision")
            delivery_keys = read.get("delivery_keys")
            if (not isinstance(delivery_keys, list) or not delivery_keys
                    or any(not isinstance(k, str) or not k.strip() for k in delivery_keys)
                    or len(delivery_keys) != len(set(delivery_keys))):
                raise ValueError("read delivery_keys must be a nonempty unique string list")
            if read.get("purpose") != "post_reload_readback" or key not in delivery_keys:
                raise ValueError("read event does not cover this delivery key")
            if item.get("evidence_ref") != read.get("tool_ref") or item.get("reload_ref") != reload.get("tool_ref"):
                raise ValueError("coverage evidence differs from actual read/reload event reference")
            if item.get("save_ref") not in (commit.get("evidence_ref"), commit.get("transaction_audit_ref")):
                raise ValueError("coverage save reference differs from actual commit")
        except (ValueError, KeyError, TypeError) as exc:
            errors.append(f"{key}: lifecycle coverage: {exc}")
    return errors
