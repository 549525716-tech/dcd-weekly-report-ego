"""Native-copy-backed locator migration; never writes source/business documents."""
import copy
import json
import re
from datetime import datetime
from html.parser import HTMLParser
from pathlib import Path


def _native(raw, label, error):
    entries = [entry for item in raw if isinstance(item, dict) for entry in item.get("entries", [])
               if entry.get("mimeType") == "docx/record"] if isinstance(raw, list) else []
    if len(entries) != 1:
        raise error(label + " requires one actual docx/record payload")
    data = json.loads(entries[0]["text"])
    roots, records = data.get("recordIds"), data.get("recordMap")
    if (not isinstance(roots, list) or not roots or len(set(roots)) != len(roots)
            or not isinstance(records, dict) or not set(roots) <= set(records)
            or len(data.get("blockIds", [])) != len(roots)):
        raise error(label + " native roots/record map are incomplete")
    for rid, row in records.items():
        if (not isinstance(row, dict) or row.get("id") != rid or not isinstance(row.get("snapshot"), dict)):
            raise error(label + " native record identity is invalid")
    return data


def _text(record):
    chunks = record["snapshot"].get("text", {}).get("initialAttributedTexts", {}).get("text", {})
    return "".join(chunks[k] for k in sorted(chunks, key=lambda k: int(k))).replace("\u200b", "")


def _children(records, rid, error):
    """Resolve both ordered children and legacy row/column cell_set tables.

    Only the observed unmerged grid is supported. Unknown/merged grids fail
    closed; a table without an explicit child schema is never an empty leaf.
    """
    snapshot = records[rid]["snapshot"]
    children = snapshot.get("children")
    if "children" in snapshot and (not isinstance(children, list)
            or any(not isinstance(v, str) or not v.strip() for v in children)
            or len(set(children)) != len(children)):
        raise error("native children must be an ordered unique record list")
    grid_fields = {"rows_id", "columns_id", "cell_set"}
    if grid_fields & set(snapshot):
        if snapshot.get("type") != "table" or not grid_fields <= set(snapshot):
            raise error("native grid requires complete table rows/columns/cell_set")
        rows, columns, cells = (snapshot[k] for k in ("rows_id", "columns_id", "cell_set"))
        for ids in (rows, columns):
            if (not isinstance(ids, list) or not ids or any(not isinstance(v, str) or not v.strip() for v in ids)
                    or len(set(ids)) != len(ids)):
                raise error("native table row/column IDs must be nonempty and unique")
        keys = [r + c for r in rows for c in columns]
        if len(set(keys)) != len(keys) or not isinstance(cells, dict) or set(cells) != set(keys):
            raise error("native table cell_set must exactly cover every row/column coordinate")
        grid = []
        for key in keys:
            cell = cells[key]
            if (not isinstance(cell, dict) or set(cell) != {"block_id", "merge_info"}
                    or not isinstance(cell["block_id"], str) or not cell["block_id"].strip()
                    or not isinstance(cell["merge_info"], dict) or set(cell["merge_info"]) != {"row_span", "col_span"}
                    or any(type(cell["merge_info"][k]) is not int or cell["merge_info"][k] != 1 for k in ("row_span", "col_span"))):
                raise error("native table cell identity/merge is invalid or unsupported; never infer merged cells")
            grid.append(cell["block_id"])
        if len(set(grid)) != len(grid):
            raise error("native table coordinates cannot share a duplicate cell record")
        if children is not None and children != grid:
            raise error("native table children and row-major cell_set schemas conflict")
        children = grid
    elif snapshot.get("type") == "table" and children is None:
        raise error("native table requires an explicit children or row/column schema")
    children = [] if children is None else children
    for child in children:
        value = records.get(child, {}).get("snapshot", {})
        if value.get("parent_id") != rid or (snapshot.get("type") == "table" and value.get("type") != "table_cell"):
            raise error("native child is missing or has a wrong parent/type")
    return children


def _selected(data, error):
    """Clipboard recordMap also carries the shared document ancestor, outside selection."""
    selected = {}
    def visit(rid):
        if rid in selected or rid not in data["recordMap"]:
            raise error("native selected record tree is missing, cyclic or duplicated")
        row = data["recordMap"][rid]
        selected[rid] = row
        for child in _children(data["recordMap"], rid, error):
            visit(child)
    for rid in data["recordIds"]:
        visit(rid)
    return selected


def _timestamp(value, error):
    try:
        result = datetime.fromisoformat(value[:-1] + "+00:00" if isinstance(value, str) and value.endswith("Z") else value)
        if result.tzinfo is None:
            raise ValueError()
        return result
    except (ValueError, TypeError):
        raise error("native capture timestamps must include timezone")


def _json_canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _native_serialization_projection(data, error):
    """Known optional serialization only; meaningful values stay exact.

    This projection alone never establishes equality: callers also require
    identical independently exported rich HTML bound to each raw native payload.
    In particular omitted/false locked metadata grants no write permission.
    """
    records = copy.deepcopy(_selected(data, error))
    for rid, record in records.items():
        snapshot = record["snapshot"]
        snapshot["children"] = _children(data["recordMap"], rid, error)
        attributed = snapshot.get("text", {}).get("initialAttributedTexts", {})
        for field in ("rows", "cols"):
            if field in attributed and attributed[field] == {}:
                del attributed[field]
        for field in ("hidden", "locked"):
            if snapshot.get(field) is False:
                del snapshot[field]
        if snapshot.get("align") == "":
            del snapshot["align"]
        if snapshot.get("type") in {"ordered", "bullet"} and type(snapshot.get("level")) is int and snapshot["level"] == 1:
            del snapshot["level"]
    return records


def _rich_html_projection(raw, native, error):
    entries = [entry for item in raw if isinstance(item, dict) for entry in item.get("entries", [])
               if entry.get("mimeType") == "text/html"]
    if len(entries) != 1 or not isinstance(entries[0].get("text"), str):
        raise error("native serialization equivalence requires each actual rich HTML export")
    class Parser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.events, self.bound_records = [], 0
        def attributes(self, attrs):
            if len({k for k, _ in attrs}) != len(attrs):
                raise error("rich HTML has ambiguous duplicate attributes")
            result = []
            for key, value in attrs:
                if key == "data-lark-record-data":
                    if _json_canonical(json.loads(value)) != _json_canonical(native):
                        raise error("rich HTML embedded native data does not match its own raw docx/record")
                    self.bound_records += 1
                    value = "<verified-own-native-record>"
                elif key == "data-data-validation":
                    value = _json_canonical(json.loads(value))
                result.append((key, value))
            return sorted(result)
        def handle_starttag(self, tag, attrs): self.events.append(("start", tag, self.attributes(attrs)))
        def handle_startendtag(self, tag, attrs): self.events.append(("empty", tag, self.attributes(attrs)))
        def handle_endtag(self, tag): self.events.append(("end", tag))
        def handle_data(self, data): self.events.append(("text", data))
        def handle_comment(self, data): self.events.append(("comment", data))
        def handle_decl(self, data): self.events.append(("declaration", data))
    parser = Parser()
    try:
        parser.feed(entries[0]["text"]); parser.close()
    except (ValueError, TypeError) as exc:
        raise error("rich HTML serialization evidence is invalid: " + str(exc)) from exc
    if parser.bound_records != 1:
        raise error("rich HTML must bind exactly one actual native-record payload")
    return parser.events


def _source_native_equal(old_raw, fresh_raw, old, fresh, error):
    if old["recordIds"] != fresh["recordIds"]:
        return False
    exact = _json_canonical(_selected(old, error)) == _json_canonical(_selected(fresh, error))
    has_html = any(entry.get("mimeType") == "text/html" for raw in (old_raw, fresh_raw)
                   for item in raw for entry in item.get("entries", []))
    if exact and not has_html:
        return True  # Legacy native-only fixtures/contracts still require exact data.
    if _json_canonical(_native_serialization_projection(old, error)) != _json_canonical(_native_serialization_projection(fresh, error)):
        return False
    return _rich_html_projection(old_raw, old, error) == _rich_html_projection(fresh_raw, fresh, error)


def _receipt_identity(row, error):
    """Two persisted receipt schemas, with no contradictory alias preference."""
    if not isinstance(row, dict):
        raise error("copy receipt block must be an object")
    for short, full in (("record", "record_id"), ("id", "block_id")):
        if short in row and full in row and str(row[short]) != str(row[full]):
            raise error("copy receipt identity aliases conflict")
    record = row.get("record", row.get("record_id"))
    block = row.get("id", row.get("block_id"))
    if not isinstance(record, str) or not record:
        raise error("copy receipt requires its actual stable record identity")
    return record, None if block is None else str(block)


def _dom_line_text(current, error):
    """Reconstruct actual ace-line breaks which DOM textContent omits."""
    class Parser(HTMLParser):
        def __init__(self):
            super().__init__(convert_charrefs=True)
            self.root, self.stack, self.lines = None, [], []
        def handle_starttag(self, tag, attrs):
            attrs = dict(attrs)
            if self.root is None: self.root = attrs
            is_line = "ace-line" in attrs.get("class", "").split() and attrs.get("data-node") == "true"
            line = len(self.lines) if is_line else (self.stack[-1][1] if self.stack else None)
            if is_line: self.lines.append("")
            ignored = attrs.get("data-enter") == "true" or (self.stack[-1][2] if self.stack else False)
            self.stack.append((tag, line, ignored))
        def handle_endtag(self, tag):
            if not self.stack or self.stack[-1][0] != tag:
                raise error("actual native text HTML is not a supported balanced line tree")
            self.stack.pop()
        def handle_data(self, value):
            if self.stack and self.stack[-1][1] is not None and not self.stack[-1][2]:
                self.lines[self.stack[-1][1]] += value.replace("\u200b", "")
    if not isinstance(current.get("html"), str):
        return None
    parser = Parser(); parser.feed(current["html"]); parser.close()
    root = parser.root or {}
    if (parser.stack or not parser.lines or root.get("data-record-id") != current["record_id"]
            or root.get("data-block-id") != current["block_id"] or root.get("data-block-type") != "text"
            or "".join(parser.lines) != current["text"].replace("\u200b", "")):
        raise error("actual native line evidence does not bind the same record and visible text")
    return "\n".join(parser.lines)


def _project_done_row_deletions(state, target, descriptors, error):
    """Only exact frozen DONE row deletions, proven by hashed native receipts."""
    import run_weekly_batch as batch
    tasks = [t for t in state["tasks"] if t["status"] == "done"
             and t["intent"].get("recipe_id") == "sheet_structure_v1"
             and t["intent"].get("operation") == "delete_rows"
             and t["intent"].get("ui_target_context", {}).get("kind") == "native_table"]
    if not isinstance(descriptors, dict) or set(descriptors) != {t["task_key"] for t in tasks}:
        raise error("DONE native row deletions require exact hash-bound structure receipt coverage")
    projected, removed = copy.deepcopy(target), set()
    for task in tasks:
        intent = task["intent"]
        rid = intent["ui_target_context"]["record_id"]
        records = projected["recordMap"]
        if rid not in records or rid not in target["recordIds"]:
            raise error("DONE structure target is not an original native table")
        table = records[rid]["snapshot"]
        _children(records, rid, error)  # Reject incomplete/merged grids first.
        rows, columns = table.get("rows_id"), table.get("columns_id")
        interval = intent.get("target_rows")
        if (not isinstance(rows, list) or not isinstance(columns, list)
                or not isinstance(interval, list) or len(interval) != 2
                or any(type(v) is not int for v in interval) or not 1 <= interval[0] <= interval[1] <= len(rows)
                or intent.get("expected_before_native_total_rows") != len(rows)
                or intent.get("expected_row_change") != -(interval[1] - interval[0] + 1)):
            raise error("DONE native deletion does not match the frozen original grid and interval")
        remaining = rows[:interval[0] - 1] + rows[interval[1]:]
        if not remaining or intent.get("expected_after_native_total_rows") != len(remaining):
            raise error("DONE native deletion row arithmetic is inconsistent")
        post = task.get("postcheck_observation", {})
        descriptor = descriptors[task["task_key"]]
        receipt_task = task
        if post.get("observed_scope") == intent["scope"] and "observed_binding" not in post:
            # Rebinding adds live aliases, not a new epoch to a finished receipt.
            # Validate this original DONE observation in its original frozen space.
            receipt_task = {k: v for k, v in task.items() if k not in {"runtime_locator", "runtime_binding"}}
        if descriptor.get("path") != post.get("observed_result_ref") or batch._postcheck_errors(receipt_task, post):
            raise error("native deletion needs its original valid DONE postcheck receipt")
        observed = batch._binding_file(descriptor, "DONE native structure receipt")
        expected_cells = [[table["cell_set"][r + c]["block_id"] for c in columns] for r in remaining]
        actual_rows = observed.get("rows", [])
        if (observed.get("url") != state["run_identity"]["report_url"]
                or observed.get("headings", [])[:2] != [state["run_identity"]["target_period"], state["run_identity"]["source_period"]]
                or [str(row.get("index")) for row in actual_rows] != [str(i) for i in range(len(remaining))]
                or [[cell.get("record") for cell in row.get("cells", [])] for row in actual_rows] != expected_cells):
            raise error("DONE structure receipt does not prove exact surviving native row/cell identities")
        def remove_tree(record):
            for child in _children(records, record, error):
                remove_tree(child)
            removed.add(record)
            del records[record]
        for row in rows[interval[0] - 1:interval[1]]:
            for column in columns:
                remove_tree(table["cell_set"][row + column]["block_id"])
        table["rows_id"] = remaining
        table["cell_set"] = {r + c: table["cell_set"][r + c] for r in remaining for c in columns}
        if "children" in table:
            table["children"] = [c for row in expected_cells for c in row]
    return projected, removed


def native_copy_projection(state, review):
    import run_weekly_batch as batch
    error = batch.BatchError
    required = {"schema", "expected_state_sha256", "previous_transition_sha256", "decision_ref", "audit_ref",
                "baseline_target", "baseline_source", "baseline_target_native", "baseline_provenance_ref",
                "fresh_snapshot", "from_binding", "to_binding", "settlement"}
    if set(review) not in (required, required | {"completed_structure_receipts"}) or state.get("mode") == "existing_draft":
        raise error("native-copy rebase requires its exact review fields and an original copied report")
    for key in ("expected_state_sha256", "decision_ref", "audit_ref", "baseline_provenance_ref"):
        if not batch._nonblank(review[key]):
            raise error("native-copy rebase review evidence is required")
    settlement = review["settlement"]
    expected = {"write_call_settled": True, "write_outcome_audited": True, "additional_write_performed": False,
                "old_controller_quiesced": True, "ownership_conflict": False}
    if (not isinstance(settlement, dict) or set(settlement) != set(expected) | {"evidence_ref"}
            or any(settlement.get(k) is not v for k, v in expected.items()) or not batch._observed_ref(settlement.get("evidence_ref"))):
        raise error("native-copy rebind requires settled audited calls and quiesced conflict-free ownership")
    identity = state["run_identity"]
    copies = [t for t in state["tasks"] if t["stage"] == "copy"]
    if len(copies) != 1 or copies[0]["status"] != "done":
        raise error("native-copy rebind requires original DONE copy; never replay Copy")
    copied = copies[0]
    receipt = copied.get("postcheck_observation", {})
    if (review["baseline_target"].get("path") != receipt.get("observed_result_ref")
            or review["baseline_source"] != {"path": copied["intent"]["source_file"], "sha256": copied["intent"]["expected_source_sha256"]}):
        raise error("native-copy baseline must be the original copy receipt and sealed source")
    before = batch._binding_file(review["baseline_target"], "copy receipt")
    source_raw = batch._binding_file(review["baseline_source"], "source native")
    source = _native(source_raw, "source", error)
    target = _native(batch._binding_file(review["baseline_target_native"], "target native"), "target", error)
    source_records, target_records = _selected(source, error), _selected(target, error)
    projected_target, removed_records = _project_done_row_deletions(
        state, target, review.get("completed_structure_receipts", {}), error)
    # The target capture predates authoring and is already bound by actual task
    # manifest hashes. A newly invented target record map cannot nominate itself.
    anchored = False
    for path, sha in {(t["intent"]["source_file"], t["intent"]["expected_source_sha256"]) for t in state["tasks"] if t["stage"] == "author"}:
        if batch._sha256(Path(path)) != sha:
            raise error("author source hash changed before native-copy rebase")
        manifest = json.loads(Path(path).read_text(encoding="utf-8"))
        desc = review["baseline_target_native"]
        anchored |= manifest.get("source_hashes", {}).get(desc["path"]) == desc["sha256"]
    if not anchored:
        raise error("target native baseline is not anchored in the frozen author manifest")
    if (not isinstance(before, dict) or before.get("url") != identity["report_url"]
            or _text(source["recordMap"][source["recordIds"][0]]) != identity["source_period"]
            or _text(target["recordMap"][target["recordIds"][0]]) != identity["target_period"]
            or set(source_records) & set(target_records)):
        raise error("native source/target periods, URL or stable identities conflict")
    old_roots = dict(zip(target["recordIds"], map(str, target["blockIds"])))
    if "blocks" in before and "content_blocks" in before and before["blocks"] != before["content_blocks"]:
        raise error("copy DOM evidence block-list aliases conflict")
    summary = {str(row.get("block_id")): row for row in before.get("blocks", before.get("content_blocks", []))}
    receipt_blocks = receipt.get("observed_result", {}).get("content_blocks", [])
    if not receipt_blocks or _receipt_identity(receipt_blocks[0], error) != (target["recordIds"][0], old_roots[target["recordIds"][0]]):
        raise error("copy receipt does not anchor the target heading")
    for row in receipt_blocks:
        rid, bid = _receipt_identity(row, error)
        # Some original section receipts carry the stable record only. Its
        # numeric identity must be corroborated by both frozen native roots
        # and the original actual copy DOM evidence; never guessed from order.
        if bid is None:
            native_row = target["recordMap"].get(rid, {})
            actual_toc = [item for item in before.get("toc", []) if item.get("href") == "#" + rid]
            if (rid not in old_roots or row.get("type") != "heading2"
                    or native_row.get("snapshot", {}).get("type") != "heading2"
                    or row.get("text") != _text(native_row)
                    or len(actual_toc) != 1 or actual_toc[0].get("text") != row["text"]):
                raise error("record-only section receipt needs exact original native heading and actual TOC proof")
            bid = old_roots.get(rid)
            saved = {"record_id": rid, "type": "heading2"}
        else:
            saved = summary.get(bid, {})
        if (old_roots.get(rid) != bid or saved.get("record_id") != rid
                or saved.get("type") != target["recordMap"][rid]["snapshot"]["type"]):
            raise error("copy receipt subset disagrees with original native target")
    snapshot = batch._binding_file(review["fresh_snapshot"], "fresh native snapshot")
    keys = {"schema", "document_url", "owner", "actor_id", "session_id", "tab_id", "observed_at", "evidence_ref",
            "complete_document", "roots", "records", "source_native"}
    binding = review["to_binding"]
    if (not isinstance(binding, dict) or set(binding) != {"actor_id", "session_id", "tab_id", "document_url"}
            or not all(batch._nonblank(v) for v in binding.values()) or binding["document_url"] != identity["report_url"]
            or not isinstance(snapshot, dict) or set(snapshot) not in (keys, keys | {"capture_batches", "identity_checkpoint"})
            or snapshot.get("schema") != "weekly-browser-native-snapshot.v1"
            or snapshot.get("complete_document") is not True or snapshot.get("owner") != identity["owner"]
            or any(snapshot.get(k) != v for k, v in binding.items()) or not batch._observed_ref(snapshot.get("evidence_ref"))):
        raise error("fresh native snapshot identity/boundaries are incomplete")
    observed_at = _timestamp(snapshot["observed_at"], error)
    fresh_source_raw = batch._binding_file(snapshot["source_native"], "fresh source native")
    fresh_source = _native(fresh_source_raw, "fresh source", error)
    if not _source_native_equal(source_raw, fresh_source_raw, source, fresh_source, error):
        raise error("source/history native content or stable identity changed")
    records, blocks, zones = {}, set(), set()
    if not isinstance(snapshot["records"], list):
        raise error("fresh native records must be a complete identity list")
    for row in snapshot["records"]:
        row_keys = {"record_id", "block_id", "zone_id", "type", "parent_record_id", "text"}
        if (not isinstance(row, dict) or not row_keys <= set(row) or set(row) - row_keys - {"html", "observed_at"}
                or any(not batch._nonblank(row.get(k)) for k in ("record_id", "block_id", "type", "parent_record_id"))
                or not isinstance(row.get("text"), str) or row["record_id"] in records or row["block_id"] in blocks
                or (row["zone_id"] is not None and (not batch._nonblank(row["zone_id"]) or row["zone_id"] in zones))):
            raise error("fresh native record/block/zone identity must be exact and one-to-one")
        records[row["record_id"]] = row
        blocks.add(row["block_id"])
        if row["zone_id"] is not None:
            zones.add(row["zone_id"])
    if "capture_batches" in snapshot:
        batches, checkpoint = snapshot["capture_batches"], snapshot["identity_checkpoint"]
        if (not isinstance(batches, list) or not batches or not isinstance(checkpoint, dict)
                or set(checkpoint) != {"observed_at", "evidence_ref", "record_ids"}
                or checkpoint["observed_at"] != snapshot["observed_at"]
                or not batch._observed_ref(checkpoint["evidence_ref"])):
            raise error("segmented capture requires actual batches and an explicit final identity checkpoint")
        latest, previous_time = {}, None
        identity_keys = {"record_id", "block_id", "zone_id", "type", "parent_record_id"}
        for capture in batches:
            required_capture = {"observed_at", "evidence_ref", "record_ids", "identities"}
            if (not isinstance(capture, dict) or not required_capture <= set(capture)
                    or set(capture) - required_capture - {"record_order"}
                    or not batch._observed_ref(capture.get("evidence_ref"))
                    or not isinstance(capture.get("record_ids"), list) or not capture["record_ids"]
                    or len(set(capture["record_ids"])) != len(capture["record_ids"])
                    or not isinstance(capture.get("identities"), list)
                    or capture.get("record_order", capture["record_ids"]) != capture["record_ids"]):
                raise error("capture batch requires exact observed identity/order evidence")
            stamp = _timestamp(capture["observed_at"], error)
            if stamp > observed_at or (previous_time is not None and stamp < previous_time):
                raise error("capture batch timestamps are future-dated or out of actual order")
            previous_time = stamp
            if [item.get("record_id") for item in capture["identities"]] != capture["record_ids"]:
                raise error("capture identity order differs from actual record order")
            for item in capture["identities"]:
                if (set(item) != identity_keys or item["record_id"] not in records
                        or any(records[item["record_id"]][k] != item[k] for k in identity_keys)):
                    raise error("record identity changed across capture batches; cannot merge different page epochs")
                latest[item["record_id"]] = stamp
        if set(latest) != set(records):
            raise error("every merged record must have a real timed capture batch")
        for rid, row in records.items():
            if "observed_at" in row and _timestamp(row["observed_at"], error) != latest[rid]:
                raise error("record timestamp differs from its last actual capture; packaging is not observation")
        ids = checkpoint["record_ids"]
        current_task = next((t for t in state["tasks"] if t["status"] != "done"), None)
        current_intent = current_task["intent"] if current_task else {}
        current_cell = current_intent.get("native_table_cell")
        if current_task is None or current_task["stage"] == "sync":
            # After writes are DONE (or only another document remains), the
            # report still needs a current read-only binding for saved QA.
            # There is no current write target: freshly verify both original
            # report boundaries instead of requiring the impossible {None}.
            required_ids = {target["recordIds"][0], source["recordIds"][0]}
        else:
            required_ids = ({current_cell[k] for k in ("table_record", "cell_record", "cell_textblock_record")} if current_cell else
                            {current_intent.get("ui_target_context", {}).get("record_id")})
        if (not isinstance(ids, list) or len(set(ids)) != len(ids) or not required_ids <= set(ids)
                or any(rid not in latest or not 0 <= (observed_at - latest[rid]).total_seconds() <= 120 for rid in ids)):
            raise error("final identity checkpoint must freshly reobserve every current task stable record")
    elif any("observed_at" in row and _timestamp(row["observed_at"], error) != observed_at for row in records.values()):
        raise error("multi-time records require capture_batches; cannot pretend simultaneous freshness")
    roots = snapshot["roots"]
    if not isinstance(roots, list) or len(roots) != len(set(roots)) or not set(roots) <= set(records):
        raise error("fresh native root order is incomplete or duplicated")
    targets = [i for i, rid in enumerate(roots) if records[rid]["type"] == "heading1" and records[rid]["text"].replace("\u200b", "") == identity["target_period"]]
    sources = [i for i, rid in enumerate(roots) if records[rid]["type"] == "heading1" and records[rid]["text"].replace("\u200b", "") == identity["source_period"]]
    if len(targets) != 1 or len(sources) != 1 or targets[0] >= sources[0]:
        raise error("native-copy rebase requires unique ordered original target/source headings")
    start, stop = targets[0], sources[0]
    end = next((i for i in range(stop + 1, len(roots)) if records[roots[i]]["type"] == "heading1"), len(roots))
    if roots[start:stop] != target["recordIds"] or roots[stop:end] != source["recordIds"]:
        raise error("native target/source top-level records or boundaries changed")
    if any(records[rid]["block_id"] != str(bid) for rid, bid in zip(fresh_source["recordIds"], fresh_source["blockIds"])):
        raise error("fresh source native Copy and DOM root block identities disagree")
    if set(records) & removed_records:
        raise error("fresh native snapshot still contains records from a verified DONE deletion")
    target_records = _selected(projected_target, error)
    for rid, row in {**target_records, **source_records}.items():
        current, old = records.get(rid, {}), row["snapshot"]
        if current.get("type") != old.get("type") or current.get("parent_record_id") != old.get("parent_id"):
            raise error("native target/source nested record type/parent changed or is missing")
        children = _children(source["recordMap"] if rid in source_records else projected_target["recordMap"], rid, error)
        if [r for r in records if records[r]["parent_record_id"] == rid] != children:
            raise error("native target/source child order changed; empty leaves and cell row/column identity are protected")
        if rid in source_records:
            actual, expected_text = current["text"].replace("\u200b", ""), _text(row)
            # UI-generated list markers are not part of the native text payload.
            candidates = {actual}
            if old.get("type") == "ordered":
                candidates.add(re.sub(r"^\d+\.", "", actual))
            if old.get("type") == "bullet" and actual.startswith("•"):
                candidates.add(actual[1:])
            if expected_text not in candidates and old.get("type") == "text":
                candidates.add(_dom_line_text(current, error))
            if expected_text not in candidates:
                raise error("source/history own text contradicts its preserved native record")
    locators = {}
    for task in state["tasks"]:
        if task["stage"] == "copy":
            continue
        intent, scope = task["intent"], task["intent"]["scope"]
        if task["stage"] == "sync":
            if set(scope) != {"sheet", "range"}:
                raise error("native report rebase cannot relocate a supporting sheet")
            batch._validate_sync_owner_binding(intent)
            continue
        match = re.fullmatch(r"block:([0-9]+)", scope.get("anchor", ""))
        ui = intent.get("ui_target_context", {})
        if (scope.get("url") != identity["report_url"] or scope.get("week") != identity["target_period"]
                or not match or ui.get("block_id") != match[1] or ui.get("record_id") not in target_records):
            raise error("native task lacks its original exact report scope and stable record")
        cell = intent.get("native_table_cell")
        anchor_rid = cell["cell_record"] if isinstance(cell, dict) else ui["record_id"]
        current = records[anchor_rid]
        zone = records[ui["record_id"]]["zone_id"]
        if isinstance(cell, dict):
            if (cell["cell_textblock_record"] != ui["record_id"] or cell["table_record"] not in target_records
                    or target["recordMap"][anchor_rid]["snapshot"].get("parent_id") != cell["table_record"]
                    or target["recordMap"][ui["record_id"]]["snapshot"].get("parent_id") != anchor_rid
                    or cell["zone_id"] != intent.get("expected_zone_id") or ui.get("zone_id") != cell["zone_id"]):
                raise error("native cell/table/textblock identities or original zone aliases conflict")
        elif anchor_rid in old_roots and old_roots[anchor_rid] != match[1]:
            raise error("native task original root block differs from frozen copy")
        if ("expected_zone_id" in intent and zone is None) or ("target_table_id" in intent and intent["target_table_id"] != match[1]):
            raise error("native task zone/table identity is unavailable or conflicts")
        locators[task["task_key"]] = {"scope": dict(scope, anchor="block:" + current["block_id"]),
            "record_id": anchor_rid, "block_id": current["block_id"], "zone_id": zone,
            "target_record_id": target["recordIds"][0], "source_record_id": source["recordIds"][0],
            "document_url": identity["report_url"], "native_copy": True,
            "textblock_record_id": ui["record_id"], "table_record_id": cell["table_record"] if cell else anchor_rid}
    return locators, observed_at
