"""Exercise real isolated Git repos. No model, Docker daemon or Telegram required."""
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time
import unittest
from unittest.mock import patch

import coding
import flow
import service
from projects import git


class CodingTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="phase 3 ")
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home/"repo"
        self.root.mkdir()
        for scope in (patch.object(coding,"JOBS", self.home/"jobs"),
                      patch.object(service,"BUDGET", self.home/"usage.json")):
            scope.start()
            self.addCleanup(scope.stop)
        self.name = "src/a file.py"
        self.original = "def f(): return 2\n"
        self.source = self.root/self.name
        self.source.parent.mkdir()
        self.source.write_text(self.original)
        (self.root/"test_a.py").write_text("import unittest\n")
        (self.root/".env").write_text("secret")
        git(self.root, "init", "-q", "--template=")
        git(self.root, "add", ".")
        git(self.root, *coding.AUTHOR, "commit", "-qm", "sample")
        self.entry = dict(root=str(self.root), file=self.name, coding=True)
        self.registry = {"app": self.entry}
        self.files = {self.name: self.original}
        self.response = json.dumps({"edits":[dict(path=self.name, old="2", new="3")]})

    def request(self):
        return coding.request("app", self.entry, self.files)

    def submit(self, passed=True):
        req = self.request()
        with patch("coding.test_tree", return_value=(passed,b"log")) as test:
            job, ok = coding.execute(req, self.response)
        self.assertEqual(ok, passed)
        self.assertEqual(self.source.read_text(), self.original)
        self.assertEqual(coding.head(self.root), req.base)
        self.assertEqual(git(self.root,"worktree","list","--porcelain").count(b"worktree "),1)
        with tarfile.open(fileobj=io.BytesIO(test.call_args.args[0])) as tar:
            self.assertEqual(set(tar.getnames()), {self.name,"test_a.py"})
            self.assertIn(b"return 3", tar.extractfile(self.name).read())
        return job

    def check(self, job, action="approve"):
        return coding.inspect_job(job.name, action, self.registry)

    def test_branch_only_after_approval(self):
        before = coding.head(self.root)
        job = self.submit()
        self.assertIn("+def f(): return 3", self.check(job,"diff"))
        self.assertFalse(git(self.root,"branch","--list","hybrid-ai/*"))
        self.assertIn("hybrid-ai/"+job.name, self.check(job))
        self.assertEqual(coding.head(self.root), before)
        self.assertEqual(self.source.read_text(), self.original)
        self.assertIn(b"return 3", git(self.root,"show","hybrid-ai/"+job.name+":"+self.name))
        with self.assertRaises(ValueError):
            self.check(job)

    def test_rejected(self):
        job = self.submit()
        self.check(job,"reject")
        with self.assertRaises(ValueError):
            self.check(job)

    def test_failed(self):
        job = self.submit(False)
        self.assertIn("failed", self.check(job,"diff"))
        with self.assertRaises(ValueError):
            self.check(job)

    def test_change_after_testing(self):
        job = self.submit()
        self.entry["coding"] = False
        with self.assertRaises(ValueError):
            self.check(job)
        self.entry["coding"] = True
        git(self.root, *coding.AUTHOR, "commit","--allow-empty","-qm","advance")
        with self.assertRaises(ValueError):
            self.check(job)
        (job/"change.patch").write_text("different")
        with self.assertRaises(ValueError):
            self.check(job,"diff")

    def test_invalid_edits(self):
        for change in [dict(path="../other.py"), dict(path="test_a.py"), dict(old=""),
                       dict(old="absent"),dict(old=" "),dict(new="2"),dict(new="\0"),
                       dict(new='password="example123"'), dict(command="pwd")]:
            part = dict(path=self.name,old="2",new="3")
            part.update(change)
            with self.subTest(change=change),self.assertRaises(ValueError):
                coding.edit(self.files,json.dumps({"edits":[part]}))
        for response in ("", "[]", "null", "{}", '{"edits":[]}'):
            with self.assertRaises(ValueError):
                coding.edit(self.files, response)

    def test_dirty_and_tests_blocked(self):
        self.entry["coding"] = False
        with self.assertRaises(ValueError):
            self.request()
        self.entry.update(coding=True,repo=True)
        with self.assertRaises(ValueError):
            coding.request("app", self.entry, {"test_a.py":"import unittest\n"})
        self.source.write_text("return 4")
        with self.assertRaises(ValueError):
            self.request()
        git(self.root, "add", self.name)
        self.source.write_text(self.original)
        with self.assertRaises(ValueError):
            self.request()

    def test_worktree_cleanup_on_error(self):
        with patch("coding.test_tree", side_effect=OSError), self.assertRaises(OSError):
            coding.execute(self.request(), self.response)
        self.assertEqual(git(self.root,"worktree","list","--porcelain").count(b"worktree "),1)
        self.assertFalse(coding.JOBS.exists())

    def test_engine_respects_docker_host(self):
        import os
        with patch.dict(os.environ, DOCKER_HOST="unix:///tmp/colima.sock", DOCKER_CONTEXT=""):
            self.assertEqual(coding.engine(), ["docker", "--host", "unix:///tmp/colima.sock"])
        with patch.dict(os.environ, DOCKER_HOST="tcp://remote:2376", DOCKER_CONTEXT=""), \
                self.assertRaises(ValueError):
            coding.engine()

    def test_docker_timeout(self):
        with patch("coding.docker",return_value=["docker"]), patch("coding.subprocess.run",
                side_effect=[subprocess.TimeoutExpired("docker",90),None]) as run:
            passed,_ = coding.test_tree(b"example")
            self.assertFalse(passed)
            cmd = run.call_args_list[0].args[0]
            for flag in ("--network=none","--cap-drop=ALL","--pull=never","--read-only"):
                self.assertIn(flag,cmd)
            self.assertEqual(run.call_args.args[0], ["docker","rm","-f",cmd[3]])

    def session(self, live=True):
        config = flow.Config()
        self.worker = service.DailyWorker(config, {"claude":"stub"}, None, live)
        session = self.session_obj = flow.Session(config,["claude"],remote=True,owner=42)
        session.pair = None
        session.project_command = service.commands(self.registry,self.worker)
        def send(text, uid=42):
            return session.receive(dict(date=int(time.time()),text=text,chat=dict(id=uid,type="private"),
                                        **{"from":dict(id=uid)}),None,self.worker.run)
        send("/project app")
        return send

    def test_telegram_one_call_private_diff(self):
        send = self.session()
        with patch("coding.docker"),patch("providers.propose",return_value=self.response) as ai, \
                patch("coding.test_tree",return_value=(True,b"ok")):
            self.assertIn("worktree", send("/code claude fix"))
            ai.assert_not_called()
            send("/project sample")
            button = self.session_obj.markup()["reply_markup"]["inline_keyboard"][0][0]
            self.assertIsNone(send(button["callback_data"], 13))
            ai.assert_not_called()
            reply = send(button["callback_data"])
            self.assertIn("code diff",reply)
            self.assertNotIn("return 3",reply)
            send(button["callback_data"])
            ai.assert_called_once_with("claude","stub","sonnet","fix",self.files)
            self.assertEqual(self.worker.budget,4)
            self.assertFalse(git(self.root,"branch","--list","hybrid-ai/*"))

    def test_cancel_and_preview(self):
        self.entry["repo"] = True
        send = self.session(False)
        send("/select 1")
        self.assertIn("worktree",send("/code claude fix"))
        send("/cancel_"+self.session_obj.pending.key)
        self.assertIsNone(self.session_obj.pending)
        send("/code claude fix")
        with patch("providers.propose") as ai:
            self.assertIn("MÔ PHỎNG",send("/approve_"+self.session_obj.pending.key))
            ai.assert_not_called()

    def test_stale_scope_before_call(self):
        send = self.session()
        send("/code claude fix")
        self.source.write_text("changed")
        with patch("coding.docker"),patch("providers.propose") as ai:
            self.assertIn("đã thay đổi", send("/approve_"+self.session_obj.pending.key))
            ai.assert_not_called()
            self.assertFalse(service.BUDGET.exists())

    def test_edit_accepts_fenced_json_only(self):
        fenced = "```json\n" + self.response + "\n```"
        updated = coding.edit(self.files, fenced)
        self.assertEqual(updated[self.name], "def f(): return 3\n")
        with self.assertRaises(ValueError):
            coding.edit(self.files, "Sure!\n" + fenced)


if __name__ == "__main__":
    unittest.main()
