"""Browser API regression tests with a disposable Git project and no external services."""
from contextlib import ExitStack
import http.client
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

import coding
import dashboard
import deploy
import flow
import service
import tasks


class DashboardTest(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.base = root/"base"
        self.base.mkdir()
        stack.enter_context(patch.multiple(deploy, BASE=self.base, SETTINGS=self.base/"settings.json",
                                          PROVIDERS=flow.CONFIG))
        stack.enter_context(patch.object(service,"BUDGET",self.base/"usage.json"))
        stack.enter_context(patch.object(coding,"JOBS",self.base/"jobs"))
        self.repo = root/"repo"
        self.repo.mkdir()
        sample = coding.demo_repo(self.repo)
        cfg = flow.Config(allow="codex")
        worker = service.DailyWorker(cfg, {"codex":"credential-example"}, None, False)
        self.queue = stack.enter_context(tasks.TaskQueue(tasks.Ledger(self.base/"web.db"), worker))
        self.app = dashboard.Dashboard(self.queue, sample, root/"samples")
        self.data = dict(project="sample", files=["stats.py"], task="check", provider="codex", kind="review")

    def test_worker_limit_changes_without_restart(self):
        self.assertEqual(self.app.api("state",{})["workers"],{"limit":1,"active":[]})
        with self.assertRaises(ValueError):
            self.app.api("workers",{"limit":8})
        self.app.api("workers",{"limit":2})
        self.assertEqual(self.queue.pool.limit(),2)
        self.assertFalse(deploy.SETTINGS.exists())
        key = self.app.api("preview",self.data)["key"]
        item = self.app.pending[0]
        with self.queue.pool.claim([item],"Mac")[2]:
            state = self.app.api("state",{})["workers"]
            self.assertEqual(state["active"][0]["key"],key)
            self.assertNotIn("repo",state["active"][0])
            self.assertEqual(state["limit"],2)

    def test_loopback_authentication_and_asset_scope(self):
        with dashboard.server(self.app) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
            thread.start()
            self.assertEqual(server.server_address[0],"127.0.0.1")
            def request(path="/api/state", method="POST", **overrides):
                headers = {"Origin":"http://"+server.host, "Authorization":"Bearer "+server.token,
                           "Content-Type":"application/json"}
                headers.update(overrides)
                conn = http.client.HTTPConnection(server.host,timeout=4)
                try:
                    conn.request(method,path,b"{}" if method=="POST" else None,headers)
                    res = conn.getresponse()
                    raw = res.read().decode()
                    self.assertNotIn(server.token,raw)
                    self.assertNotIn("credential-example",raw)
                    self.assertEqual(res.getheader("Cache-Control"), "no-store")
                    return res.status,raw
                finally:
                    conn.close()
            try:
                self.assertEqual(request(Authorization="")[0],403)
                self.assertEqual(request(Origin="https://example.invalid")[0],403)
                self.assertEqual(request(Host="example.invalid")[0],403)
                self.assertEqual(request(**{"Content-Type":"text/plain"})[0],403)
                self.assertEqual(request("/../settings.json","GET")[0],404)
                self.assertEqual(request("/api/state","GET")[0],404)
                for url in dashboard.ASSETS:
                    status,body = request(url,"GET")
                    self.assertEqual(status,200)
                    self.assertTrue(body)
                status,raw = request()
                self.assertEqual(status,200)
                self.assertFalse(json.loads(raw)["live"])
            finally:
                server.shutdown()
                thread.join()

    def test_exact_snapshot_and_replay_guard(self):
        self.queue.worker.live = True
        original = (self.repo/"stats.py").read_text()
        preview = self.app.api("preview",self.data)
        (self.repo/"stats.py").write_text("print('new content')")
        with patch("flow.review",return_value="result") as model, patch("flow.print"), \
                patch("flow.save_report",return_value="review-safe.txt"):
            model.assert_not_called()
            payload = dict(key=preview["key"],confirm="LIVE")
            self.app.api("submit",payload)
            with self.assertRaises(ValueError):
                self.app.api("submit",payload)
            with self.queue.cv:
                self.assertTrue(self.queue.cv.wait_for(lambda: not self.queue.pending and not self.queue.active,4))
            model.assert_called_once_with("codex","credential-example","","check",{"stats.py":original},None)
            row = self.app.api("state",{})["tasks"][0]
            self.assertEqual(row["artifact"],"review-safe.txt")
            self.assertEqual(row["state"],"done")
            self.assertIn("Codex",row["result"])

    def test_live_confirmation_and_expiry(self):
        self.queue.worker.live = True
        with patch("flow.review") as model:
            preview = self.app.api("preview",self.data)
            with self.assertRaises(ValueError):
                self.app.api("submit",{"key":preview["key"]})
            preview = self.app.api("preview",self.data)
            with patch("dashboard.time.monotonic",return_value=time.monotonic()+flow.TTL+2), \
                    self.assertRaises(ValueError):
                self.app.api("submit",{"key":preview["key"], "confirm":"LIVE"})
            self.assertFalse(service.BUDGET.exists())
            model.assert_not_called()

    def test_only_registered_files_and_models(self):
        for overrides in [dict(files=["test_stats.py"]),dict(files=["../stats.py"]),dict(files=[]),
                          dict(project="other"),dict(provider="claude"),dict(kind="code")]:
            with self.subTest(overrides=overrides),self.assertRaises(ValueError):
                self.app.api("preview",dict(self.data,**overrides))
        self.assertEqual(self.app.api("files",self.data)["names"],("stats.py",))

    def test_demo_approval_bound_to_diff(self):
        before = coding.head(self.repo)
        with patch("coding.test_tree",return_value=(True,b"OK")):
            diff = self.app.api("demo",{})
        self.assertIn("diff --git",diff["detail"])
        self.assertFalse(coding.JOBS.exists())
        for changes in (dict(digest="bad"),dict(base="bad"),dict(ticket="wrong")):
            with self.assertRaises(ValueError):
                self.app.api("approve",dict(diff,**changes))
        result = self.app.api("approve",diff)
        self.assertIn("hybrid-ai/"+diff["id"],result["message"])
        self.assertEqual(coding.head(self.repo),before)
        self.assertEqual(self.app.api("state",{})["jobs"][0]["state"],"approved")
        with self.assertRaises(ValueError):
            self.app.api("approve",diff)

    def test_failure_can_only_reject(self):
        with patch("coding.test_tree",return_value=(False,b"failed")):
            diff = self.app.api("demo",{})
        with self.assertRaises(ValueError):
            self.app.api("approve",diff)
        self.app.api("reject",self.app.api("diff",diff))
        self.assertEqual(self.app.api("diff",diff)["state"],"rejected")
        self.assertFalse(coding.git(self.repo,"branch","--list","hybrid-ai/*"))

    def test_review_approved_diff_without_publishing(self):
        coding.git(self.repo,"config","remote.origin.url","https://gitlab.com/group/sample.git")
        with patch("coding.test_tree",return_value=(True,b"OK")),patch("pulls.publish") as publish:
            diff = self.app.api("demo",{})
            with self.assertRaises(ValueError):
                self.app.api("pr",diff)
            self.app.api("approve",diff)
            info = self.app.api("pr",diff)
            self.assertTrue(info["title"].startswith("Draft: "))
            self.assertTrue(info["demo"])
            data = dict(id=diff["id"],commit=info["commit"],digest=info["digest"],provider="codex")
            with self.assertRaises(ValueError):
                self.app.api("prreview",dict(data,commit="changed"))
            review = self.app.api("prreview",data)
            self.assertEqual(review["files"],["change.patch"])
            self.assertFalse(review["live"])
            self.app.api("submit",review)
            with self.assertRaises(ValueError):
                self.app.api("publish",data)
            publish.assert_not_called()

    def test_configuration_and_artifacts_are_scoped(self):
        with patch("deploy.configure") as configure:
            for name in ["sample","--help","../test"]:
                with self.assertRaises(ValueError):
                    self.app.api("add",dict(root=str(self.repo),name=name))
            configure.assert_not_called()
            self.app.api("add",dict(root=str(self.repo),name="repo",files="stats.py"))
            configure.assert_called_once_with("project",["add","repo",str(self.repo),"--file=stats.py"])
        for action, params in [("diff",{"id":".."}),("report",{"name":"../settings.json"}),
                               ("report",{"name":"review-unknown.txt"}),("shell",{})]:
            with self.assertRaises(ValueError):
                self.app.api(action,params)

    def test_alerts_and_studio_runtime_enable(self):
        with self.queue.cv:
            for i in range(12):
                self.queue.replies.append(f"Ngân sách ngày đã đạt {i}%")
        state = self.app.api("state", {})
        self.assertEqual(len(state["alerts"]), 10)
        self.assertEqual(state["alert_seq"], 12)
        self.assertEqual(state["alerts"][-1], "Ngân sách ngày đã đạt 11%")
        self.assertEqual(self.app.results, {})
        settings = deploy.load_settings()
        runtime = dict(profile="pytest", image="sha256:" + "a" * 64, manifest="b" * 64)
        settings["projects"] = {"example": dict(root=str(self.repo), file="stats.py", studio=dict(runtime=runtime))}
        deploy.save_json(deploy.SETTINGS, settings)
        with patch("coding.docker") as docker_check, patch("deploy.configure") as configure:
            self.app.api("enable", dict(name="example", root=str(self.repo)))
            docker_check.assert_called_once_with(runtime=runtime)
            configure.assert_called_once_with("code", ["enable", "example"])

    def test_locked_settings_and_changed_registration(self):
        settings = deploy.load_settings()
        settings["projects"] = {"example":dict(root=str(self.repo),file="stats.py")}
        deploy.save_json(deploy.SETTINGS,settings)
        preview = self.app.api("preview",dict(self.data,project="example"))
        deploy.save_json(deploy.SETTINGS,dict(settings,projects={}))
        with self.assertRaises(ValueError):
            self.app.api("submit",{"key":preview["key"]})
        with patch("deploy.configure") as configure, dashboard.exclusive("deploy.lock"), self.assertRaises(ValueError):
            self.app.api("add",dict(root=str(self.repo),name="repo"))
        configure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
