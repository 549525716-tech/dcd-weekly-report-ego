#!/usr/bin/env python3
"""Run the maintained weekly regression release gate without live UI mutations."""
from __future__ import annotations
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from run_weekly_batch import _atomic_save


def verify(output):
    scripts = Path(__file__).resolve().parent
    node = shutil.which("node")
    commands = [("python_full_suite", [sys.executable, "-m", "unittest", "discover", "-p", "test_*.py", "-v"])]
    if node:
        commands.append(("js_sender_failure_injection", [node, "--test", "--test-reporter=tap", "test_weekly_ui_executor.mjs", "test_weekly_safe_screenshot.mjs", "test_resume_sender_bridge.mjs", "test_batch_readback.mjs"]))
    for name in ("check_write_intent", "resolve_report_period", "validate_profile",
                 "validate_sheet_write_receipt", "validate_browser_session_ledger", "validate_live_run_ledger"):
        commands.append((name, [sys.executable, name + ".py", "--self-test"]))
    results = []
    for label, command in commands:
        began = time.monotonic()
        try:
            proc = subprocess.run(command, cwd=scripts, capture_output=True, text=True, timeout=60,
                                  env={**os.environ, "WEEKLY_TEST_PYTHON": sys.executable})
            log = proc.stdout + proc.stderr
            count = re.search(r"Ran (\d+) tests", log) if label == "python_full_suite" else re.search(r"# tests (\d+)", log)
            skips = re.search(r"skipped=(\d+)", log) if label == "python_full_suite" else re.search(r"# skipped (\d+)", log)
            skipped = int(skips.group(1)) if skips else 0
            results.append({"name": label, "status": "PASS" if proc.returncode == 0 and not skipped else "FAIL",
                            "returncode": proc.returncode, "seconds": round(time.monotonic()-began, 3),
                            "test_methods": int(count.group(1)) if count else None, "skipped": skipped, "log": log})
        except subprocess.TimeoutExpired:
            results.append({"name": label, "status": "FAIL", "seconds": round(time.monotonic()-began, 3),
                            "error": "test subprocess exceeded 60s; no live browser was involved"})
    if node is None:
        results.append({"name": "js_sender_failure_injection", "status": "FAIL", "error": "Node executable missing"})
    files = sorted(p for p in scripts.parent.rglob("*") if p.is_file()
                   and p.suffix in (".py", ".mjs", ".md", ".json", ".yaml") and "__pycache__" not in p.parts)
    hashes = {str(p.relative_to(scripts.parent)): hashlib.sha256(p.read_bytes()).hexdigest() for p in files}
    report = {"schema": "weekly-execution-release-tests.v1",
              "status": "PASS" if all(r["status"] == "PASS" for r in results) else "FAIL",
              "tested_at": datetime.now(timezone.utc).isoformat(), "results": results, "source_hashes": hashes,
              "coverage": {
                  "wrong_task_payload": "actual queue-to-sender bridge rejects stale task before UI send",
                  "clipboard_observer_race": "real bridge changes clipboard during observation; zero Paste and zero attempts",
                  "queue_claim_race": "real competing queue CLI cannot mutate pending state inside claim",
                  "bounded_update_adoption": "real bridge executes amendment and sheet_update with zero copy and preserved historical state",
                  "current_update_authorization": "same-owner/doc/week but changed target or revision is rejected before send; begin-to-claim authorization change also blocks",
                  "timeout_after_effect": "new executor instance audits persisted ticket; one send only",
                  "partial_read_batch": "injected clock forces bounded slice, durable checkpoint before next item",
                  "changed_preimage": "audited damaged span directly corrected with original final/style contract",
                  "repeated_confirmation": "technical/internal issues cannot enter user-action channel; duplicate question suppressed",
                  "no_progress": "injected clock actually blocks dispatch at 120/300 seconds",
                  "screenshot_limits": "pre-capture viewport/pixel guards and PNG/JPEG output dimension checks; no unbounded screenshot fallback",
                  "crash_resume": "stable-record locator rebinding preserves frozen business intent and completed tasks; old session tickets cannot dispatch",
                  "historical_invariants": "full existing tests and copy/sheet/lifecycle/final-acceptance self-tests",
              },
              "limits": ["Synthetic UI/faults; no formal Feishu document was modified.",
                         "Not proof of live browser latency, rich-copy fidelity or host controller release.",
                         "Local correctness and real JS/Python bridge integration, not production end-to-end acceptance."]}
    _atomic_save(Path(output).resolve(), report)
    print(json.dumps({"status": report["status"], "output": str(Path(output).resolve()),
                      "suites": [{k:v for k,v in r.items() if k != "log"} for r in results]}, ensure_ascii=False))
    return 0 if report["status"] == "PASS" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    raise SystemExit(verify(parser.parse_args().output))
