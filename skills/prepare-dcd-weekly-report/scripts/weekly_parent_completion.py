"""Read-only full-week coverage for a disjoint native-tag supplemental batch.

This proves completed source-backed slots, never whole-delivery acceptance.
It does not update parent state, navigate, dispatch, or create new dropdowns.
"""
import json
import math
import re
from datetime import date
from html.parser import HTMLParser
from pathlib import Path

from weekly_native_resume import _native, _rich_html_projection
from weekly_resume_guards import evidence, assert_quiescent


def rectangle(value):
    match = re.fullmatch(r"([A-Z]+)([1-9]\d*)(?::([A-Z]+)([1-9]\d*))?", str(value))
    if not match:
        raise ValueError("supplemental ranges require exact rectangular A1 coordinates")
    def col(text):
        result = 0
        for char in text:
            result = result * 26 + ord(char) - 64
        return result
    c1, r1 = col(match[1]), int(match[2])
    c2, r2 = col(match[3] or match[1]), int(match[4] or match[2])
    if c2 < c1 or r2 < r1:
        raise ValueError("supplemental rectangle is reversed")
    return r1, c1, r2, c2


def stable_sheet(task):
    intent = task["intent"]
    candidates = [intent.get("ui_target_context", {}).get("record_id"),
                  task.get("runtime_locator", {}).get("table_record_id")]
    candidates = [v for v in candidates if v]
    if not candidates or len(set(candidates)) != 1:
        raise ValueError("native sheet requires one consistent stable record identity")
    if intent.get("target_sheet") not in (None, candidates[0]):
        raise ValueError("target sheet differs from stable native record")
    return candidates[0]


class NativeSheets(HTMLParser):
    """Parse only rich clipboard sheet wrappers with stable native record IDs."""
    VOID = {"meta", "br", "img", "input", "hr", "link", "col", "wbr"}
    def __init__(self, native):
        super().__init__(convert_charrefs=True)
        self.native, self.stack, self.tables = native, [], {}
        self.table = self.row = self.cell = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        rid = self.stack[-1][1] if self.stack else None
        if attrs.get("data-type") == "sheet":
            ids = re.findall(r"(?:^|\s)old-record-id-([^\s]+)", attrs.get("class", ""))
            if (len(ids) != 1 or ids[0] not in self.native["recordIds"]
                    or self.native["recordMap"][ids[0]]["snapshot"].get("type") != "sheet"):
                raise ValueError("actual HTML sheet wrapper must bind its selected native record")
            rid = ids[0]
        if tag not in self.VOID:
            self.stack.append((tag, rid))
        if tag == "table" and rid is not None:
            if self.table is not None or rid in self.tables:
                raise ValueError("actual native sheet has nested or duplicate tables")
            self.table = []; self.tables[rid] = self.table
        elif tag == "tr" and self.table is not None:
            self.row = []; self.table.append(self.row)
        elif tag in {"td", "th"} and self.table is not None:
            if self.row is None or self.cell is not None or any(attrs.get(k, "1") != "1" for k in ("rowspan", "colspan")):
                raise ValueError("native tag cells require an unmerged explicit grid")
            self.cell = {"attrs": attrs, "text": ""}; self.row.append(self.cell)

    def handle_endtag(self, tag):
        if tag in {"td", "th"}: self.cell = None
        if tag == "tr": self.row = None
        if tag == "table": self.table = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                del self.stack[i:]; break

    def handle_data(self, value):
        if self.cell is not None:
            self.cell["text"] += value


def _parent_receipts(parent, batch):
    for task in parent["tasks"]:
        post = task.get("postcheck_observation")
        if not isinstance(post, dict):
            raise ValueError("completed parent requires every original postcheck receipt")
        batch._canonical_binding_observation(task, post)
        receipt_task = task
        if post.get("observed_scope") == task["intent"]["scope"] and "observed_binding" not in post:
            receipt_task = {k: v for k, v in task.items() if k not in {"runtime_locator", "runtime_binding"}}
        reobserved = bool(set(post) & batch.FAILED_REOBSERVATION_KEYS)
        if reobserved and (post.get("reobservation_of_failure_evidence") != task.get("failure", {}).get("evidence")
                or post.get("write_call_settled") is not True or post.get("write_outcome_audited") is not True
                or post.get("additional_write_performed") is not False or not post.get("reobservation_audit_ref")):
            raise ValueError("parent failure reobservation must retain its complete settled readonly audit")
        failures = batch._postcheck_errors(receipt_task, post, failed_reobservation=reobserved)
        if failures:
            raise ValueError("completed parent receipt rejected: " + "; ".join(failures))
    batch._validate_canonical_consumers(parent["tasks"], final=True)


def _runtime_ledger(parent, runtime):
    """Keep the original event/ticket ledger intact, not just apparently idle."""
    from weekly_execution_runtime import Runtime, digest
    tickets, events = runtime.get("tickets"), runtime.get("events")
    if not isinstance(tickets, dict) or not isinstance(events, list):
        raise ValueError("parent runtime requires its complete ticket and event ledgers")
    tasks = {task["task_key"]: task for task in parent["tasks"]}
    prepared, dispatched, verified = {}, {}, {}
    lifecycle = {"prepared", "dispatched", "local_effect_verified", "local_effect_reconciled"}
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("parent runtime event must be an object")
        key, kind = event.get("ticket"), event.get("kind")
        if key is None and kind not in lifecycle:
            continue
        token = tickets.get(key) if isinstance(key, str) else None
        if not isinstance(token, dict) or token.get("task_key") not in tasks:
            raise ValueError("parent runtime event references a missing ticket or task")
        if ((kind in lifecycle or "task_key" in event) and event.get("task_key") != token["task_key"]):
            raise ValueError("parent runtime event and ticket task identities disagree")
        if kind == "prepared":
            if key in prepared:
                raise ValueError("parent runtime ticket has duplicate prepared origins")
            prepared[key] = event
        elif kind == "dispatched":
            if key not in prepared or key in dispatched:
                raise ValueError("parent runtime dispatch has no unique prior preparation")
            dispatched[key] = event
        elif kind in {"local_effect_verified", "local_effect_reconciled"}:
            if key not in dispatched or key in verified:
                raise ValueError("parent runtime verification has no unique prior dispatch")
            verified[key] = event
    if set(tickets) != set(prepared):
        raise ValueError("every parent runtime ticket requires its actual prepared event")
    for key, token in tickets.items():
        if (type(token.get("attempt")) is not int or token["attempt"] < 1
                or token["attempt"] > tasks[token["task_key"]]["attempts"]
                or (token.get("status") == "DONE" and key not in verified)
                or (key in verified and token.get("status") != "DONE")):
            raise ValueError("parent runtime ticket attempt or completion conflicts with its event history")
    # The immutable completed tasks, not two mutually erasable ledgers, anchor
    # coverage. Only the existing manual copy/structure routes and validated
    # zero-write reconciliation are ticketless; every transport attempt remains.
    expected = set()
    for task in parent["tasks"]:
        recipe = task["intent"]["recipe_id"]
        if task.get("completion_mode") == "verified_existing":
            if task["attempts"] != 0:
                raise ValueError("verified-existing receipt cannot have a transport attempt")
            continue
        if ((recipe == "weekly_native_copy_v1" and task["stage"] == "copy")
                or (recipe == "sheet_structure_v1" and task["stage"] == "author")):
            continue
        if recipe not in {"prose_inline_v1", "sheet_values_v1"} or type(task["attempts"]) is not int or task["attempts"] < 1:
            raise ValueError("parent task has no supported ticketless or transported completion route")
        expected.update((task["task_key"], n) for n in range(1, task["attempts"] + 1))
    actual = [(token["task_key"], token["attempt"]) for token in tickets.values()]
    if len(set(actual)) != len(actual) or set(actual) != expected:
        raise ValueError("parent transport ledger must exactly cover every frozen task attempt")
    # Reuse the sender's pure payload/intent derivation, without loading or
    # modifying runtime. Original receipts keep their original binding epoch.
    adapter = Runtime.__new__(Runtime)
    for key, token in tickets.items():
        task = tasks[token["task_key"]]
        post = task["postcheck_observation"]
        receipt_task = task
        if post.get("observed_scope") == task["intent"]["scope"] and "observed_binding" not in post:
            receipt_task = {k: v for k, v in task.items() if k not in {"runtime_locator", "runtime_binding"}}
        stamps = [token.get("created_at"), token.get("dispatched_at")]
        if (key not in dispatched or any(type(v) not in (int, float) or not math.isfinite(v) for v in stamps)
                or stamps[0] > stamps[1] or token.get("settled") is not True):
            raise ValueError("parent completed transport requires its actual settled dispatch receipt")
        if token["attempt"] == task["attempts"]:
            action = adapter.action(receipt_task)
            required = {"status": "DONE", "preflight_digest": digest(task.get("preflight_observation")),
                "intent_digest": digest(adapter.effective_intent(receipt_task)), "action_digest": digest(action),
                "binding_digest": digest(receipt_task.get("runtime_binding") if receipt_task.get("runtime_locator") is not None else None),
                "result_ref": post.get("observed_result_ref")}
            if (not isinstance(task.get("preflight_observation"), dict)
                    or any(token.get(k) != v for k, v in required.items())
                    or key not in verified or verified[key].get("evidence") != post.get("observed_result_ref")
                    or dispatched[key].get("action_kind") != action["kind"]
                    or (verified[key]["kind"] == "local_effect_verified" and verified[key].get("action_kind") != action["kind"])):
                raise ValueError("parent final ticket must bind its actual intent/payload/preflight/binding/postcheck receipt")
        else:
            # This narrow supplemental route supports the existing original-
            # epoch failed attempts. It does not infer their old preflight from
            # the successful replacement attempt or erase their settled audit.
            original = {k: v for k, v in task.items() if k not in {"runtime_locator", "runtime_binding"}}
            history = task.get("failure_history", [])
            if (token["attempt"] > len(history) or not history[token["attempt"] - 1].get("evidence")
                    or token.get("status") not in {"DISPATCHED", "UNCERTAIN", "REVOKED"}
                    or token.get("intent_digest") != digest(adapter.effective_intent(original))
                    or token.get("action_digest") != digest(adapter.action(original))
                    or token.get("binding_digest") != digest(None)
                    or not re.fullmatch(r"[0-9a-f]{64}", str(token.get("preflight_digest", "")))
                    or not token.get("audit_ref") or not any(e.get("kind") == "audit" and e.get("ticket") == key
                        and e.get("evidence") == token["audit_ref"] for e in events)):
                raise ValueError("parent old transport attempt must retain its original intent and matching settled historical audit")


def validate_parent_completion(plan, tasks, identity, *, batch):
    ref = plan["parent_completion"]
    if (plan.get("mode") != "existing_draft" or not isinstance(ref, dict)
            or set(ref) != {"schema", "state", "runtime", "native_snapshot", "scope_revision"}
            or ref.get("schema") != "weekly-parent-completion.v1"
            or ref.get("scope_revision") != identity["scope_revision"]):
        raise ValueError("parent completion requires exact existing-draft evidence and revision")
    parent_path, runtime_path, native_path = (evidence(ref[k]) for k in ("state", "runtime", "native_snapshot"))
    if runtime_path != parent_path.with_suffix(parent_path.suffix + ".runtime.json"):
        raise ValueError("parent runtime must be its original companion, not an unrelated empty runtime")
    parent, runtime = batch._load_state(parent_path), batch._json_file(runtime_path, "parent runtime")
    if (runtime.get("schema") != "weekly-execution-runtime.v1" or not isinstance(runtime.get("tickets"), dict)
            or runtime.get("incident") is not None):
        raise ValueError("parent runtime must retain its settled ticket ledger without an open incident")
    if parent.get("plan_variant") not in {"copy_bootstrap", "full_v1"} or parent.get("run_id") == plan["run_id"]:
        raise ValueError("supplement requires a distinct original full-week parent, never another supplement")
    batch._validate_integrity(parent)
    if not parent["tasks"] or any(t.get("status") != "done" for t in parent["tasks"]):
        raise ValueError("every required original parent task must be DONE")
    assert_quiescent(parent, runtime)
    _runtime_ledger(parent, runtime)
    _parent_receipts(parent, batch)
    previous = parent["run_identity"]
    cutoff = date.fromisoformat(identity["target_cutoff"])
    canonical = f"{cutoff:%Y-%m}-W{(cutoff.day - 1) // 7 + 1}"
    if (any(previous.get(k) != identity[k] for k in ("owner", "report_url", "target_cutoff"))
            or identity["target_period"] != canonical
            or not batch._draft_heading_matches(previous["target_period"], canonical)):
        raise ValueError("supplement owner/document/cutoff/canonical period differs from completed parent")
    covered = set()
    for source in {t["intent"]["source_file"] for t in parent["tasks"]}:
        try:
            doc = json.loads(Path(source).read_text(encoding="utf-8"))
        except (ValueError, UnicodeError):
            continue
        if not isinstance(doc, dict) or "weekly_business_contract" not in doc:
            continue
        contract = doc["weekly_business_contract"]
        from weekly_business_contract import enforce_profile_refresh
        enforce_profile_refresh({}, mode="full_week", identity=previous, contracts=[contract])
        if (contract.get("period_key") != canonical or type(doc.get("scope_revision")) not in (int, str)
                or str(doc["scope_revision"]) != identity["scope_revision"]):
            raise ValueError("completed source contract does not bind canonical period and frozen source revision")
        hashes = doc.get("source_hashes")
        if not isinstance(hashes, dict) or not hashes:
            raise ValueError("completed source-backed coverage requires its hashed source proofs")
        for path, sha in hashes.items(): evidence({"path": path, "sha256": sha})
        covered.update(k for k in ("daily_vehicle", "independent_paid") if k in contract["required_fields"]
                       and contract.get("policies", {}).get(k) == "required_source_backed")
    if covered != {"daily_vehicle", "independent_paid"}:
        raise ValueError("completed parent is missing source-backed daily/independent coverage")
    raw = json.loads(native_path.read_text(encoding="utf-8"))
    native = _native(raw, "supplement native snapshot", ValueError)
    _rich_html_projection(raw, native, ValueError)
    parser = NativeSheets(native)
    parser.feed(next(e["text"] for a in raw for e in a["entries"] if e["mimeType"] == "text/html"))
    parser.close()
    prior_keys = {t["task_key"] for t in parent["tasks"]}
    rectangles = []
    for task in tasks:
        intent = task["intent"]
        if (task["task_key"] in prior_keys or task["stage"] != "author" or intent["recipe_id"] != "sheet_values_v1"
                or intent.get("scope", {}).get("url") != identity["report_url"]):
            raise ValueError("supplement permits only new author native tag-value tasks")
        rid, rect = stable_sheet(task), rectangle(intent.get("target_range"))
        if intent.get("table_identity_ref") != str(native_path) + "#record=" + rid:
            raise ValueError("supplement table identity must reference the exact hashed actual native snapshot")
        r1, c1, r2, c2 = rect
        rows = parser.tables.get(rid)
        if (not rows or r1 < 2 or r2 > len(rows) or c2 > len(rows[0]) or c2 != c1 + 1
                or any(len(row) != len(rows[0]) for row in rows)):
            raise ValueError("tag supplement must target an existing complete two-column native tag rectangle")
        headers = [cell["text"].strip() for cell in rows[0]]
        if (headers[0] not in {"商户ID", "商家ID"} or headers[3].lower() != "c2负责人"
                or headers[c1 - 1:c2] not in [["掉签归因", "回捞规划"], ["下降归因", "下周增发规划"]]):
            raise ValueError("supplement is limited to actual attribution and planning native tag columns")
        previous_sheets = [t for t in parent["tasks"] if t["stage"] == "author"
                           and t["intent"]["recipe_id"] == "sheet_values_v1"
                           and stable_sheet(t) == rid]
        if not previous_sheets:
            raise ValueError("supplement table must already belong to the completed parent author scope")
        for other in previous_sheets:
            rectangles.append((rid, rectangle(other["intent"]["target_range"])))
        for other_id, (a, b, y, z) in rectangles:
            if other_id == rid and max(r1, a) <= min(r2, y) and max(c1, b) <= min(c2, z):
                raise ValueError("supplement overlaps an already written parent or supplemental rectangle")
        rectangles.append((rid, rect))
        doc = batch._json_file(Path(intent["source_file"]), "native tag source")
        payload = doc
        for part in intent["payload_pointer"].strip("/").split("/"):
            payload = payload[part.replace("~1", "/").replace("~0", "~")]
        values = payload.get("values")
        if (str(doc.get("scope_revision")) != identity["scope_revision"] or payload.get("stable_record_id") != rid
                or payload.get("target_range") != intent["target_range"] or payload.get("native_total_rows") != len(rows)
                or intent.get("expected_native_total_rows") != len(rows) or not isinstance(values, list)
                or len(values) != r2 - r1 + 1 or any(not isinstance(row, list) or len(row) != 2 for row in values)
                or payload.get("values_tsv") != "".join("\t".join(row) + "\n" for row in values)
                or payload.get("column_specs") != intent.get("column_specs")):
            raise ValueError("tag payload does not exactly bind its native rectangle, revision and values")
        ids = [rows[row - 1][0]["text"].strip() for row in range(r1, r2 + 1)]
        if payload.get("merchant_ids") != ids or len(set(ids)) != len(ids) or any(not re.fullmatch(r"[1-9]\d*", v) for v in ids):
            raise ValueError("tag payload merchant IDs differ from actual same-row native identities")
        for row_number, values_row in zip(range(r1, r2 + 1), values):
            row = rows[row_number - 1]
            if row[3]["text"].strip() != identity["owner"]:
                raise ValueError("native tag row belongs to another owner")
            for offset, value in enumerate(values_row):
                cell = row[c1 - 1 + offset]
                dv = json.loads(cell["attrs"].get("data-data-validation", "null"))
                if (not isinstance(value, str) or not isinstance(dv, dict) or dv.get("type") != "list"
                        or not isinstance(dv.get("formulas"), list) or not dv["formulas"]
                        or dv.get("options", {}).get("supportMultipleValues") is not False
                        or dv.get("options", {}).get("ignoreCase") is not False
                        or dv.get("options", {}).get("shouldHighlightValidData") is not True
                        or (value != "" and value not in dv["formulas"])
                        or any(k.startswith("data-sheet-formula") for k in cell["attrs"])):
                    raise ValueError("each tag requires an existing actual native list rule permitting its exact value")
                spec = intent["column_specs"][offset]
                if spec.get("kind") != "text" or value not in spec.get("allowed_values", []):
                    raise ValueError("native tag value differs from the sealed text-column allowed values")
    # Prevent an in-flight external parent edit from silently changing the proof.
    for name in ("state", "runtime", "native_snapshot"): evidence(ref[name])
    return frozenset(covered)
