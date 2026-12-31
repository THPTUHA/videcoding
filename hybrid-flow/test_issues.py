"""Offline issue intake, private Telegram decisions and real queue integration."""
from argparse import Namespace
from pathlib import Path
import json
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import coding
import deploy
import issues
import providers
import service
import tasks
import workers
from projects import git


class Intake(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.entry = coding.demo_repo(self.base)
        git(self.base, "config", "remote.origin.url", "git@github.com:org/repo.git")
        self.settings = dict(projects={"app":self.entry}, live=True, owner=42, bot_id=8, allow="claude")
        self.cfg = providers.Config(allow="claude")
        self.spec = issues.binding(self.settings, "app", self.cfg, "claude", "bot", ["stats.py"])
        self.entry["issues"] = self.spec
        self.row = dict(number=13, state="open", title="Average", body="Return zero for empty input",
                        labels=[dict(name="bot")], updated_at="2026-01-01T10:00:00Z")
        self.worker = service.DailyWorker(self.cfg, {"claude":"test"}, "other file", True)
        self.worker.scope = "other · other.py"
        self.queue = Mock(worker=self.worker, pool=workers.Pool(self.base))
        self.queue.submit.side_effect = lambda item: "Đã nhận /job_"+item.key
        self.api = Mock()
        self.api.call.return_value = {"message_id":28}
        self.read = Mock(return_value="test")
        self.monitor = issues.Monitor(self.settings, self.api, self.queue, self.read, self.base)
        self.raw = '{"steps":["Kiểm tra đầu vào."],"tests":["Gọi average([])."]}'
        self.budget = self.base/"usage.json"
        self.mock("service.BUDGET", self.budget)
        self.complete = self.mock("providers.complete", return_value=self.raw)
        self.request = self.mock("issues.Source.request", side_effect=lambda method,path:
                                  [self.row] if path.startswith("?") else self.row)

    def mock(self, *args, **kwargs):
        item = patch(*args, **kwargs)
        self.addCleanup(item.stop)
        return item.start()

    def offer(self, choice=0):
        self.monitor.scan("app")
        msg = self.api.call.call_args.kwargs
        self.assertEqual(msg["chat_id"],42)
        data = msg["reply_markup"]["inline_keyboard"][0][choice]["callback_data"]
        self.assertIn(data,msg["text"])
        self.assertLessEqual(len(data),64)
        return {"callback_query":{"id":"abc","from":{"id":42},"data":data,
                "message":{"message_id":28, "chat":{"id":42, "type":"private"}}}}

    def test_enable_and_disable_script(self):
        self.entry.pop("issues")
        self.mock("deploy.PROVIDERS",providers.CONFIG)
        self.mock("providers.doctor",return_value={"claude":"test"})
        save = self.mock("deploy.save_json")
        self.mock("builtins.print")
        self.mock("sys.stdin.isatty",return_value=True)
        answer = self.mock("builtins.input",return_value="no")
        args = Namespace(operation="enable",name="app",mode="claude",label="bot",select="1")
        with self.assertRaises(ValueError):
            issues.command(self.settings,args,self.read)
        self.request.assert_not_called()
        save.assert_not_called()
        answer.return_value = "ENABLE app"
        issues.command(self.settings,args,self.read)
        self.assertEqual(self.entry["issues"],self.spec)
        self.read.assert_called_once_with("hybrid-ai.github")
        args.operation = "disable"
        issues.command(self.settings,args,self.read)
        self.assertNotIn("issues",self.entry)
        self.assertEqual(save.call_count,2)

    def test_filters(self):
        source = issues.Source(self.spec,self.read)
        self.assertEqual(source.endpoint,"/repos/org/repo/issues")
        for change in [dict(pull_request={}),dict(state="closed"),dict(labels=[]),dict(confidential=True),
                       dict(title="hidden\u202etext"),dict(number=True),dict(body="a"*6001),
                       dict(body="ghp_"+"a"*40),dict(body="glpat-"+"a"*30)]:
            self.assertIsNone(issues.parse(dict(self.row,**change),source,"app"))
        for raw in ["{}",'{"steps":[],"tests":["x"]}',"a"*4001,self.raw.replace("đầu","x\n"),
                    self.raw.replace("đầu","/issue_yes_"),self.raw.replace("đầu","sk-"+"a"*35)]:
            with self.assertRaises(ValueError):
                issues.task_text(raw)

    def test_gitlab_pagination_and_iid(self):
        source = issues.Source(dict(self.spec,repo="org/sub/repo",host="gitlab.com"),self.read)
        self.assertEqual(source.endpoint,"/api/v4/projects/org%2Fsub%2Frepo/issues")
        row = dict(self.row,iid=4,description="body",state="opened",labels=["bot"])
        self.request.side_effect = [[{}]*20,[row]]
        self.assertEqual(issues.parse(list(source.pages())[-1],source,"app").number,4)
        self.assertIn("state=opened",self.request.call_args.args[1])
        self.assertIn("page=2",self.request.call_args.args[1])
        self.read.assert_called_once_with("hybrid-ai.gitlab")

    def test_owner_only_idempotent_no_source_in_plan(self):
        update = self.offer()
        cb = update["callback_query"]
        self.assertNotIn("sum(xs)",self.complete.call_args.args[-1])
        self.assertIn(self.row["body"],self.complete.call_args.args[-1])
        self.assertNotIn(self.row["body"],self.api.call.call_args.kwargs["text"])
        self.assertFalse(self.monitor.decide({"message":{"text":"/approve_123"}}))
        for change in [dict(message_id=29),dict(chat=dict(id=42,type="group")),dict(via_bot={})]:
            self.monitor.decide(dict(callback_query=dict(cb,message=dict(cb["message"],**change))))
        self.monitor.decide(dict(callback_query=dict(cb,**{"from":{"id":43}})))
        self.queue.submit.assert_not_called()
        self.monitor.decide(update)
        self.monitor.decide(update)
        self.queue.submit.assert_called_once()
        self.monitor.scan("app")
        self.complete.assert_called_once()
        self.assertNotIn(self.row["body"].encode(),self.monitor.history.path.read_bytes())

    def test_fallback_decline_retry(self):
        cb = self.offer(1)["callback_query"]
        msg = dict(cb["message"],text=cb["data"],date=0,**{"from":{"id":42}})
        self.monitor.decide({"message":msg})
        self.assertEqual(len(self.monitor.pending),1)
        self.monitor.decide({"message":dict(msg,date=int(time.time()))})
        self.assertEqual(self.monitor.history.recent()[0][-1],"declined")
        self.queue.submit.assert_not_called()
        with patch("deploy.BASE",self.base), patch("builtins.print"):
            issues.command(self.settings,Namespace(operation="retry",name="app",number=13),self.read)
        self.assertEqual(self.monitor.history.recent(),[])

    def test_expiration(self):
        update = self.offer()
        with patch("issues.time.monotonic",return_value=time.monotonic()+301):
            self.monitor.decide(update)
        self.queue.submit.assert_not_called()
        self.assertEqual(self.monitor.history.recent()[0][-1],"expired")

    def test_restart_cannot_replay(self):
        update = self.offer()
        other = issues.Monitor(self.settings,self.api,self.queue,self.read,self.base)
        other.decide(update)
        other.scan("app")
        self.queue.submit.assert_not_called()
        self.complete.assert_called_once()
        self.assertEqual(other.history.recent()[0][-1],"interrupted")

    def test_reserve_last_call_and_simulation(self):
        for _ in range(4):
            self.worker.charge()
        self.monitor.scan("app")
        self.request.assert_not_called()
        with self.assertRaises(ValueError):
            self.worker.charge(reserve=1)
        self.assertEqual(json.loads(self.budget.read_text())["calls"],4)
        monitor = issues.Monitor(dict(self.settings,live=False),self.api,self.queue,self.read,self.base)
        self.assertFalse(monitor.enabled)
        self.complete.assert_not_called()

    def test_malformed_output_does_not_loop(self):
        self.complete.return_value = "malformed"
        with self.assertRaises(ValueError):
            self.monitor.scan("app")
        self.monitor.scan("app")
        self.api.call.assert_not_called()
        self.complete.assert_called_once()
        self.assertEqual(self.monitor.history.recent()[0][-1],"failed")

    def test_recheck_before_code(self):
        self.monitor.decide(self.offer())
        item = self.queue.submit.call_args.args[0]
        self.mock("service.keychain_read",return_value="test")
        self.mock("service.load_settings",return_value=self.settings)
        self.mock("coding.docker")
        propose = self.mock("providers.propose")
        for diff in [dict(state="closed"),dict(labels=[]),dict(body="new"),dict(updated_at="later")]:
            with patch.dict(self.row,diff):
                self.assertIn("Đã dừng",self.worker.run(item))
        git(self.base,"config","remote.origin.url","https://github.com/org/other.git")
        self.assertIn("Đã dừng",self.worker.run(item))
        self.assertEqual(json.loads(self.budget.read_text())["calls"],1)
        propose.assert_not_called()

    def test_full_queue_preserves_chat_project(self):
        ledger = tasks.Ledger(self.base/"tasks.db")
        self.mock("service.load_settings",return_value=self.settings)
        self.mock("service.keychain_read",return_value="test")
        self.mock("coding.docker")
        propose = self.mock("providers.propose",return_value="edits")
        execute = self.mock("coding.execute",return_value=(self.base/"abcd",True))
        with tasks.TaskQueue(ledger,self.worker,"Telegram") as queue:
            self.monitor.queue = queue
            cb = self.offer()["callback_query"]
            self.monitor.decide({"message":dict(cb["message"],text=cb["data"],date=int(time.time()),
                                                  **{"from":{"id":42}})})
            with queue.cv:
                self.assertTrue(queue.cv.wait_for(lambda: not queue.pending and not queue.active,10))
        with ledger.connect() as db:
            self.assertEqual(db.execute("SELECT project,state FROM tasks").fetchall(),[("app","done")])
        self.assertEqual(self.worker.scope,"other · other.py")
        self.assertEqual(self.worker.content,"other file")
        self.assertIn("stats.py",propose.call_args.args[-1])
        self.assertNotIn(self.row["body"],propose.call_args.args[-2])
        self.assertEqual(json.loads(self.budget.read_text())["calls"],2)
        execute.assert_called_once()
