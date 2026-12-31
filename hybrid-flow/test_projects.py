"""Phase 2 integration tests with temporary Git repositories, no provider traffic."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import flow
import providers
from projects import Project
import service


class ProjectTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="AI repo ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.entry = {"root": str(self.root), "repo": True}
        self.git("init", "-q")
        self.put("a.py", "def answer(): return 42")
        self.put("module/b.py", "from a import answer")
        self.git("add", ".")

    def git(self, *args):
        subprocess.run(["/usr/bin/git", "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                        "-c", "user.name=Test", "-c", "user.email=local@example.invalid",
                        "-C", self.root, *args], check=True, capture_output=True,
                       env={"PATH":"/usr/bin:/bin","GIT_CONFIG_GLOBAL":os.devnull,"GIT_CONFIG_NOSYSTEM":"1"})

    def put(self, name, text):
        f = self.root / name
        f.parent.mkdir(exist_ok=True, parents=True)
        f.write_text(text, encoding="utf-8")

    def test_index_filter(self):
        for name in (".env", "credentials.json", ".hidden/a.py", "vendor/lib.ts", "binary.png",
                     "local.properties", "keys.p12", "secrets.py", "build/b.kt"):
            self.put(name, "sample")
        (self.root/"alias.py").symlink_to(self.root/"a.py")
        self.git("add", ".")
        self.put("untracked.swift", "sample")
        self.assertEqual(Project(self.entry).names, ("a.py","module/b.py"))

    def test_ignore_git_environment(self):
        with patch.dict(os.environ, GIT_DIR="/nonexistent", GIT_INDEX_FILE="/nonexistent"):
            self.assertEqual(len(Project(self.entry).names), 2)

    def test_changed_staged_unstaged(self):
        self.git("commit", "-qm", "baseline")
        repo = Project(self.entry)
        with self.assertRaises(ValueError):
            repo.pick("changed")
        self.put("a.py","staged")
        self.git("add","a.py")
        self.put("module/b.py","unstaged")
        files = repo.pick("changed").files
        self.assertEqual(files, {"a.py":"staged","module/b.py":"unstaged"})

    def test_precommit_and_stable_ids(self):
        repo = Project(self.entry)
        self.assertEqual(repo.pick("changed").files, repo.pick("all").files)
        self.put("0.py", "new")
        self.git("add", "0.py")
        self.assertEqual(list(repo.pick("2,2").files), ["module/b.py"])
        self.git("rm", "--cached", "module/b.py")
        with self.assertRaises(ValueError):
            repo.pick("2")

    def test_explicit_scope(self):
        repo = Project({"root":str(self.root), "files":["module/b.py"]})
        self.assertEqual(tuple(repo.pick("all").files),("module/b.py",))
        for choice in ("0", "2", "1,-1", "a.py", "", "../a.py"):
            with self.subTest(choice=choice), self.assertRaises(ValueError):
                repo.pick(choice)

    def test_replaced_parent(self):
        repo = Project(self.entry)
        (self.root/"module").rename(self.root/"real")
        (self.root/"module").symlink_to(self.root/"real")
        with self.assertRaises((OSError,ValueError)):
            repo.pick("2")

    def test_sensitive_content_and_binary(self):
        repo = Project(self.entry)
        for secret in ('api_key = "example-value"', "-----BEGIN PRIVATE KEY-----", "hello\0world",
                       "AIzaSyAbCdEfGhIjKlMnOpQrStUvWxYz", "sk-ant-api03-abcdefghijklmno12345",
                       "github_pat_11ABCDEFGH_0123456789abcdef", "sk_live_51AbCdEfGhIjKlMnOpQrSt",
                       "npm_1234567890abcdefghijklmno",
                       "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6y"):
            self.put("a.py",secret)
            with self.subTest(value=secret), self.assertRaises(ValueError):
                repo.pick("all")

    def test_size_and_paging(self):
        self.put("a.py", "â"*16000)
        self.put("module/b.py", "z"*16001)
        with self.assertRaisesRegex(ValueError,"48000"):
            Project(self.entry).pick("all")
        for i in range(12):
            self.put(f"new{i}.kt","val i=0")
        self.git("add",".")
        repo = Project(self.entry)
        self.assertIn("/files_2",repo.page())
        self.assertIn("13.",repo.page(2))
        with self.assertRaises(ValueError):
            repo.page(3)
        with self.assertRaises(ValueError):
            repo.pick("all")

    @patch("providers.run_cli",return_value="result")
    def test_payload(self,run):
        files = Project(self.entry).pick("1,2").files
        providers.review("codex","fake","","review",files)
        prompt=run.call_args.args[-1]
        self.assertEqual(json.loads(prompt.split("\n",1)[1])["files"],files)
        self.assertNotIn(str(self.root),prompt)

    def session(self):
        config=flow.Config(allow="codex")
        self.worker=flow.Worker(config,{"codex":"fake"},"sample",True)
        self.s=flow.Session(config,["codex"],remote=True,owner=99)
        self.s.pair=None
        self.s.project_command=service.commands({"app":self.entry},self.worker)

    def send(self,text,uid=99):
        return self.s.receive({"text":text,"from":{"id":uid},"date":int(time.time()),
                               "chat":{"id":uid,"type":"private"}},None,self.worker.run)

    @patch("flow.print")
    @patch("flow.save_report",return_value="output.txt")
    @patch("flow.review",return_value="result")
    def test_telegram_approval_freezes_files(self,review,save,log):
        self.session()
        self.assertIsNone(self.send("/project app",7))
        self.assertIn("module/b.py",self.send("/project_app"))
        self.send("/task hello")
        self.assertIsNone(self.s.pending)
        self.send("/select 1,2")
        before=dict(self.worker.content)
        prompt=self.send("/review codex inspect")
        self.assertIn("module/b.py",prompt)
        self.assertIn("a.py",prompt)
        self.put("a.py","modified")
        self.send("/select 2")
        self.send("/project sample")
        key=self.s.pending.key
        self.send("/approve_"+key,7)
        review.assert_not_called()
        self.send("/approve_"+key)
        self.send("/approve_"+key)
        review.assert_called_once()
        self.assertEqual(review.call_args.args[4],before)
        self.assertIn("module/b.py",save.call_args.args[0])
        self.assertNotIn("from a import answer",save.call_args.args[0])

    def test_invalid_selection_discards_old_content(self):
        self.session()
        self.send("/project app")
        self.send("/select all")
        self.assertTrue(self.worker.content)
        self.send("/select 99")
        self.assertIsNone(self.worker.content)
        self.send("/review codex check")
        self.assertIsNone(self.s.pending)

    def test_quota_shared_between_processes(self):
        self.session()
        with patch("service.BUDGET",self.root/"quota.json"):
            w1=service.DailyWorker(self.worker.config,{}, "",True)
            w2=service.DailyWorker(self.worker.config,{}, "",True)
            w2.refresh()
            for _ in range(5):
                w1.charge()
            with self.assertRaises(ValueError):
                w2.charge()


if __name__=="__main__":
    unittest.main()
