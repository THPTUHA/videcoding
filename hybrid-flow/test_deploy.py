import json
from pathlib import Path
import plistlib
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import deploy
import flow
import service


class SetupTest(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory(prefix="hybrid tests ")
        self.addCleanup(root.cleanup)
        self.root = Path(root.name).resolve()

    def test_launch_agent(self):
        job = plistlib.loads(plistlib.dumps(deploy.plist()))
        self.assertTrue(job["RunAtLoad"])
        self.assertEqual(job["ProgramArguments"][-1], "serve")
        self.assertNotIn("-c", job["ProgramArguments"])
        self.assertEqual(set(job["EnvironmentVariables"]), {"PATH", "LANG"})
        self.assertNotIn("TOKEN", str(job))
        self.assertTrue(job["WorkingDirectory"].startswith(str(Path.home().resolve())))

    def test_keychain_secret_only_on_stdin(self):
        result = subprocess.CompletedProcess([],0,b"abc+def/1:secret\n")
        with patch("service.subprocess.run",return_value=result) as command:
            service.keychain_write("hybrid-ai.telegram.111", "abc+def/1:secret")
            for call in command.call_args_list:
                self.assertNotIn("abc+def/1:secret",str(call.args))
            self.assertIn(b"abc+def/1:secret",command.call_args_list[0].kwargs["input"])
            self.assertIn("-a",command.call_args_list[1].args[0])
            with self.assertRaises(ValueError):
                service.keychain_write("hybrid-ai.deepseek","a\nb")

    def test_block_alert_bot_and_webhook(self):
        import os
        with patch.dict(os.environ, HYBRIDAI_BLOCKED_BOTS="prod_alert_bot"):
            for username in ("prod_alert_bot","otherbot"):
                api=Mock()
                api.call.side_effect=[{"username":username,"is_bot":True},{"url":"https://example.invalid"}]
                with self.assertRaises(ValueError):
                    service.identity(api)
                self.assertNotIn("getUpdates",str(api.call.call_args_list))

    def test_pair_only_verified_owner(self):
        api=Mock()
        def update(i,uid,kind):
            return {"update_id":i,"message":{"from":{"id":uid},"chat":{"type":kind,"id":uid},
                                             "text":"/start testcode"}}
        api.call.side_effect=[[update(1,7,"private"),update(2,42,"group")],[update(3,42,"private")]]
        with patch("service.secrets.token_hex",return_value="testcode"), patch("service.print"):
            self.assertEqual(service.pair(api,{"username":"test_bot"},42),42)
            self.assertEqual(api.call.call_args.kwargs["offset"],3)

    def test_only_tracked_file(self):
        repo=self.root/"test project"
        repo.mkdir()
        subprocess.run(["git","init","-q",str(repo)],check=True)
        for name in ("app.py","other.py",".env"):
            (repo/name).write_text("example")
        (repo/"linked").symlink_to(repo/"app.py")
        subprocess.run(["git","-C",str(repo),"add","app.py",".env","linked"],check=True)
        entry={"root":str(repo),"file":"app.py"}
        self.assertEqual(service.project_file(entry),"example")
        for path in ("linked","../app.py","other.py",".env","/tmp"):
            with self.assertRaises(ValueError):
                service.project_file(dict(entry,file=path))

    def test_freeze_project_during_approval(self):
        cfg=flow.Config()
        session=flow.Session(cfg, ["codex"],owner=40,remote=True)
        session.pair=None
        worker=flow.Worker(cfg,{"codex":"cli"},"old",False)
        session.project_command=service.commands({"one":{"file":"sample.py"}},worker)
        def send(text,uid=40):
            return session.receive({"date":int(time.time()),"text":text,"from":{"id":uid},
                "chat":{"type":"private","id":uid}},None,worker.run)
        with patch("service.project_file",return_value="new") as read:
            self.assertIsNone(send("/project one",41))
            read.assert_not_called()
            self.assertIn("one",send("/projects"))
            send("/project_one")
            self.assertEqual(worker.content,"new")
            send("/review codex check")
            send("/project sample")
            self.assertEqual(worker.content,"new")
            send("/cancel "+session.pending.key)
            send("/project sample")
            self.assertNotEqual(worker.content,"new")

    def test_daily_budget_survives_restart(self):
        cfg=flow.Config()
        with patch("service.BUDGET",self.root/"test.json"):
            w=service.DailyWorker(cfg,{}, "", True)
            w.charge()
            w2=service.DailyWorker(cfg,{}, "", True)
            w2.refresh()
            self.assertEqual(w2.budget,4)

    def test_release_failure_rolls_back(self):
        old=self.root/"old"
        new=self.root/"new"
        old.mkdir()
        new.mkdir()
        current=self.root/"current"
        current.symlink_to(old)
        with patch.multiple(deploy, BASE=self.root,CURRENT=current,RELEASES=self.root,
                            PREVIOUS=self.root/"previous",loaded=Mock(return_value=True),
                            stop=Mock(),start=Mock(side_effect=[RuntimeError("failed"),None])):
            with self.assertRaises(RuntimeError):
                deploy.activate(new)
            self.assertEqual(current.resolve(),old)

    def test_result_forwarding_is_opt_in(self):
        cfg=flow.Config()
        worker=flow.Worker(cfg,{"codex":"cli"},"content",True)
        item=flow.Pending("id","txt",0,flow.Plan("codex",("codex",)))
        with patch("flow.review",return_value="review-text"),patch("flow.print"),patch("flow.save_report"):
            self.assertNotIn("review-text",worker.run(item))
            worker.include_results=True
            self.assertIn("review-text",worker.run(item))

    def test_trim_log_and_blocked_bots_env(self):
        import os
        log = self.root / "service.log"
        log.write_bytes(b"A" * 200 + b"B" * 50)
        deploy.trim_log(log, limit=100, keep=50)
        self.assertEqual(log.read_bytes(), b"B" * 50)
        link = self.root / "link.log"
        link.symlink_to(log)
        deploy.trim_log(link, limit=10, keep=5)
        self.assertEqual(log.read_bytes(), b"B" * 50)
        with patch.dict(os.environ, HYBRIDAI_BLOCKED_BOTS="prod_alert_bot"):
            self.assertEqual(deploy.environment()["HYBRIDAI_BLOCKED_BOTS"], "prod_alert_bot")


if __name__=="__main__":
    unittest.main()
