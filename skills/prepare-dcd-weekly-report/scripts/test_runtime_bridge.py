"""Integration tests use the installed JS module and real Python CLI, no fake bridge."""
from __future__ import annotations
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
import test_execution_runtime as fixtures
from test_update_batch import UpdateBatchFixture
from test_update_runtime import request_for


class BridgeTests(unittest.TestCase):
    def test_bounded_update_modes_use_actual_sender_without_copy(self):
        node = shutil.which("node")
        self.assertIsNotNone(node)
        for mode, wrong_target in (("amendment", False), ("sheet_update", False), ("sheet_update", True)):
            with self.subTest(mode=mode, wrong_target=wrong_target), tempfile.TemporaryDirectory() as temp:
                f = UpdateBatchFixture(Path(temp), mode)
                historical = Path(temp) / "existing-full-week-state.json"
                historical.write_bytes(b'{"status":"VERIFIED","untouched":true}')
                historical_bytes = historical.read_bytes()
                self.assertEqual(f.call("init")[0], 0)
                continuation = Path(temp) / "continuation.json"
                request = request_for(f)
                if wrong_target:
                    request["authorized_tasks"][0].update(sheet="marketing-plan", range="B15:C15", owner_cell="A15")
                continuation.write_text(json.dumps(request), encoding="utf-8")
                config = {"state":str(f.state_path), "continuation":str(continuation),
                    "python":sys.executable, "expectBlocked":wrong_target, "steps":[{"key":t["task_key"],
                    "kind":"prose" if t["stage"] == "author" else "sheet",
                    "before":f.preflight(t["task_key"]), "after":f.postcheck(t["task_key"])}
                    for t in f.plan["tasks"]]}
                config_path = Path(temp) / "bridge-input.json"
                config_path.write_text(json.dumps(config), encoding="utf-8")
                proc = subprocess.run([node, str(Path(__file__).with_name("test_update_bridge.mjs")),
                    str(config_path)], capture_output=True, text=True, timeout=30)
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                self.assertEqual(json.loads(proc.stdout)["status"], "PASS")
                state = json.loads(f.state_path.read_text())
                self.assertTrue(all(t["stage"] != "copy" and
                    t["status"] == ("outstanding" if wrong_target else "done") and
                    t["attempts"] == (0 if wrong_target else 1) for t in state["tasks"]))
                self.assertEqual(historical.read_bytes(), historical_bytes)

    def test_real_bridge_normal_timeout_restart_and_stale_task(self):
        node = shutil.which("node")
        self.assertIsNotNone(node, "Node is required for the actual execution bridge")
        for scenario in ("normal", "lost-readback", "stale", "clipboard-race"):
            with self.subTest(scenario=scenario):
                f = fixtures.RuntimeTests()
                f.setUp()
                try:
                    proc = subprocess.run([node, str(Path(__file__).with_suffix(".mjs")),
                        str(f.fixture.state), str(f.continuation), sys.executable, scenario],
                        capture_output=True, text=True, timeout=30)
                    self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
                    self.assertEqual(json.loads(proc.stdout)["status"], "PASS")
                finally:
                    f.tearDown()


if __name__ == "__main__": unittest.main()
