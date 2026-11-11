"""Read-only applied-date guard for Aeolus's observed DOM snapshot format.

Hashes bind the retained raw capture, not its authenticity. The caller must
capture actual tool output; this validator does not certify live UI, visibility,
export contents or amount equality. A loaded DOM node may be cached offscreen.
"""
from __future__ import annotations

import hashlib
import re
from datetime import date
from pathlib import Path


def validate_date_evidence(source, *, owner, start, end, cutoff, expected_role="current_mtd"):
    evidence = source.get("date_evidence")
    if not isinstance(evidence, dict) or evidence.get("schema") != "aeolus-date-evidence.v1":
        raise ValueError("independent paid date_evidence with raw applied UI capture is required")
    role = evidence.get("role")
    if role not in {"current_mtd", "week", "day", "comparison"} or role != expected_role:
        raise ValueError("date_evidence source role mismatch; comparison/week/day cannot feed current MTD")
    try:
        first, last, boundary = (date.fromisoformat(value) for value in (start, end, cutoff))
    except (TypeError, ValueError) as exc:
        raise ValueError("date_evidence requires ISO dates") from exc
    if [d.isoformat() for d in (first, last, boundary)] != [start, end, cutoff]:
        raise ValueError("date_evidence requires exact YYYY-MM-DD")
    if first > last or last > boundary:
        raise ValueError("date_evidence window reversed or beyond report cutoff")
    if role == "current_mtd" and (first != boundary.replace(day=1) or last != boundary):
        raise ValueError("current MTD must be report-month first day through report cutoff")
    if role == "comparison" and last >= boundary.replace(day=1):
        raise ValueError("comparison must precede the report month")
    if role == "day" and first != last:
        raise ValueError("day source must have a one-day window")
    for key in ("raw_ui_path", "raw_ui_sha256", "observation_ref", "result_excerpt"):
        if not isinstance(evidence.get(key), str) or not evidence[key].strip():
            raise ValueError(f"date_evidence.{key} is required")
    digest = evidence["raw_ui_sha256"]
    if not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
        raise ValueError("date_evidence raw UI SHA256 must be an actual 64-hex digest")
    path = Path(evidence["raw_ui_path"])
    if not path.is_absolute() or not path.is_file():
        raise ValueError("date_evidence raw UI capture must be an existing absolute file")
    try:
        raw = path.read_bytes()
        text = raw.decode("utf-8")
    except (OSError, UnicodeError) as exc:
        raise ValueError("date_evidence raw UI capture is unreadable") from exc
    if hashlib.sha256(raw).hexdigest() != digest.lower():
        raise ValueError("date_evidence raw UI SHA256 mismatch")
    # Only the observed dashboard-global Time control supplies this card.
    # Local graphs can have different ranges and must not override it.
    ranges = re.findall(
        r'^\s*- generic: 时间\s*\n\s*- generic: ["\']?(\d{4}-\d{2}-\d{2})\s*~\s*(\d{4}-\d{2}-\d{2})["\']?\s*$',
        text, re.MULTILINE)
    if role == "day" and not ranges:
        singles = re.findall(r'^\s*- generic: 时间\s*\n\s*- generic: ["\']?(\d{4}-\d{2}-\d{2})["\']?\s*$',
                             text, re.MULTILINE)
        ranges = [(value, value) for value in singles]
    if ranges != [(start, end)] or len(re.findall(r'^\s*- generic: 时间\s*$', text, re.MULTILINE)) != 1:
        raise ValueError("date_evidence applied global time does not match source window; input boxes/filenames are not evidence")
    if not re.search(r'^\s*- tab "独立付费管理" \[selected\]:?\s*$', text, re.MULTILINE):
        raise ValueError("date_evidence must observe the selected 独立付费管理 panel")
    if re.search(r"查询中|加载中|正在查询|正在加载|\[busy\]|aria-busy[=: ]+[\"']?true", text, re.IGNORECASE):
        raise ValueError("date_evidence query is not complete")
    # An open date editor is not proof of an applied range, even when a prior
    # range and cached card remain visible behind it.
    if re.search(r'^\s*- (?:textbox|dialog).*\d{4}-\d{2}-\d{2}', text, re.MULTILINE):
        raise ValueError("date_evidence contains an unapplied date editor")
    excerpt = evidence["result_excerpt"]
    if text.count(excerpt) != 1:
        raise ValueError("date_evidence result excerpt must uniquely match the raw UI capture")
    scope = evidence.get("result_scope")
    if scope == "owner_amount_card" and role == "current_mtd":
        card = re.fullmatch(
            r'\s*- generic: ["\']?' + re.escape(owner) + r'["\']?\s*\n'
            r'\s*- generic: 独立付费金额\s*\n\s*- generic: ["\']?\d[\d,]*(?:\.\d+)?["\']?\s*', excerpt)
        if not card:
            raise ValueError("date_evidence requires the owner-specific independent-paid amount card, not an author summary")
    elif scope == "independent_paid_detail":
        if not re.fullmatch(r'\s*- generic: 车商独立付费明细\s*', excerpt):
            raise ValueError("date_evidence detail result must identify the actual independent-paid detail table")
    else:
        raise ValueError("date_evidence result_scope must locate current MTD card or detail; week/day/comparison require detail, not a cached monthly card")
    capture = evidence.get("visible_result_capture")
    if (not isinstance(capture, dict)
            or any(not isinstance(capture.get(k), str) or not capture[k].strip()
                   for k in ("path", "sha256", "observation_ref"))
            or not re.fullmatch(r"[0-9a-fA-F]{64}", capture["sha256"])):
        raise ValueError("date_evidence visible result screenshot path/SHA256/tool reference is required")
    capture_path = Path(capture["path"])
    if not capture_path.is_absolute() or not capture_path.is_file():
        raise ValueError("date_evidence visible result screenshot must be an existing absolute file")
    try:
        image_bytes = capture_path.read_bytes()
    except OSError as exc:
        raise ValueError("date_evidence visible result screenshot is unreadable") from exc
    if hashlib.sha256(image_bytes).hexdigest() != capture["sha256"].lower():
        raise ValueError("date_evidence visible result screenshot SHA256 mismatch")
    if not (image_bytes.startswith(b"\x89PNG\r\n\x1a\n") or image_bytes.startswith(b"\xff\xd8\xff")):
        raise ValueError("date_evidence visible result capture must be a PNG/JPEG screenshot, not text")
    # The independent reviewer must inspect this image: bytes/hash matching
    # does not establish visibility, refreshed table values or amount truth.
    return {"role": role, "window_start": start, "window_end": end,
            "observation_ref": evidence["observation_ref"], "raw_ui_sha256": digest.lower(),
            "result_scope": scope, "visible_result_sha256": capture["sha256"].lower(),
            "evidence_status": "raw_capture_checked_requires_visual_and_amount_qa"}


def validate_independent_paid_closeout(contract, evidence):
    """Final-ledger check: a separate post-extraction observation of current MTD."""
    if "independent_paid" not in contract.get("required_fields", []):
        return
    cutoff = contract["cutoff"]
    start = date.fromisoformat(cutoff).replace(day=1).isoformat()
    result = validate_date_evidence({"date_evidence": evidence}, owner=contract["owner"],
                                    start=start, end=cutoff, cutoff=cutoff)
    original = contract.get("independent_paid", {}).get("date_evidence", {})
    if result["observation_ref"] == original.get("observation_ref"):
        raise ValueError("independent paid closeout requires a new observation after extraction/comparison, not the initial capture")
    original_path = original.get("raw_ui_path")
    if (not isinstance(original_path, str) or not original_path.strip()
            or Path(evidence["raw_ui_path"]).resolve() == Path(original_path).resolve()):
        raise ValueError("independent paid closeout requires a separate immutable raw UI capture path, not an alias of the initial file")
    return result
