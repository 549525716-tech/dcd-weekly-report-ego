"""Current bounded authorization must not follow an obsolete sealed plan."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from test_update_batch import UpdateBatchFixture
from weekly_execution_runtime import Runtime, RuntimeError_


def request_for(fixture):
    # Synthetic current-user request compiler, NEVER a live authorization source.
    tasks = []
    for task in fixture.plan["tasks"]:
        intent, target = task["intent"], task["verified_target"]
        item = {"task_key": task["task_key"], "recipe_id": intent["recipe_id"],
                "scope": target["scope"], "owner": target["owner"]}
        if "sheet" in target:
            item.update(sheet=target["sheet"], range=target["range"])
        if task["stage"] == "sync":
            item["owner_cell"] = intent["owner_identity"]["cell"]
        tasks.append(item)
    identity = fixture.identity
    return {"mode":fixture.plan["mode"], "scope_revision":identity["scope_revision"],
            "target_cutoff":identity["target_cutoff"], "authorized_tasks":tasks,
            "continuation":{"identity":{"owner":identity["owner"],
                "report_url":identity["report_url"], "period":identity["target_period"]},
                "workflow_authorized":True, "authorization_ref":fixture.plan["authorization_ref"], "issues":[]}}


class UpdateRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.f = UpdateBatchFixture(Path(self.temp.name), "sheet_update")
        self.assertEqual(self.f.call("init")[0], 0)
        self.request = request_for(self.f)
        self.path = self.f.root / "current-request.json"
        self.save(self.request)
        self.runtime = Runtime(self.f.state_path, self.path)

    def tearDown(self): self.temp.cleanup()

    def save(self, value): self.path.write_text(json.dumps(value), encoding="utf-8")

    def test_exact_current_authorization_dispatches(self):
        ticket = self.runtime.begin(self.f.preflight("support_update"))["ticket"]
        self.assertEqual(self.runtime.claim(ticket)["status"], "DISPATCH_ONCE")

    def test_stale_same_week_authorization_scope_never_dispatches(self):
        mutations = [("mode", "amendment"), ("scope_revision", "current-2"),
                     ("target_cutoff", "2026-10-10"), ("authorized_tasks", [])]
        for key, value in mutations:
            with self.subTest(key=key):
                self.save(dict(self.request, **{key:value}))
                with self.assertRaises(RuntimeError_): self.runtime.inspect()
        for key, value in [("sheet", "marketing-plan"), ("range", "B15:C15"),
                           ("owner_cell", "A15"), ("task_key", "old-task"), ("owner", "另一个人")]:
            with self.subTest(key=key):
                request = copy.deepcopy(self.request)
                request["authorized_tasks"][0][key] = value
                self.save(request)
                with self.assertRaises(RuntimeError_): self.runtime.inspect()

    def test_authorization_change_after_begin_blocks_claim(self):
        ticket = self.runtime.begin(self.f.preflight("support_update"))["ticket"]
        self.request["continuation"]["authorization_ref"] = "user://new-scope"
        self.save(self.request)
        with self.assertRaises(RuntimeError_): self.runtime.claim(ticket)
        runtime = json.loads(self.runtime.path.read_text())
        self.assertEqual(runtime["tickets"][ticket]["status"], "PREPARED")

    def test_simple_packet_and_conflicting_legacy_target_are_rejected(self):
        self.save(self.request["continuation"])
        with self.assertRaises(RuntimeError_): self.runtime.inspect()
        self.request["verified_target"] = {"url":self.f.identity["report_url"],
            "owner":self.f.identity["owner"], "period":self.f.identity["target_period"],
            "sheet":"marketing-plan", "range":"B15:C15", "preflight_ref":"fixture://new-target"}
        self.save(self.request)
        with self.assertRaises(RuntimeError_): self.runtime.inspect()


if __name__ == "__main__": unittest.main()
