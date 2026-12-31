"""Phase 4 contract tests with in-process Telegram and provider doubles."""
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import coding
import flow
import service
import tasks


class QueueTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(prefix="tasks test ")
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.log = tasks.Ledger(self.home/"queue.db")
        self.cfg = flow.Config()
        self.worker = service.DailyWorker(self.cfg, {"codex":"private-key", "claude":"cli"},
                                          {"file.py":"private-data"}, True)
        self.worker.scope = "scope-one"
        for mock in (patch("service.BUDGET", self.home/"usage.json"),
                     patch("flow.print"), patch("flow.save_report",return_value="/private/review-test.txt")):
            mock.start()
            self.addCleanup(mock.stop)

    def item(self, n, names=("codex",)):
        plan = flow.Plan("all" if len(names)>1 else names[0], names)
        return flow.Pending(f"{n:012x}", "private-task", time.monotonic()+60, plan)

    def wait(self, queue):
        with queue.cv:
            self.assertTrue(queue.cv.wait_for(lambda: not queue.active and not queue.pending, 5))

    def session(self, queue):
        session = flow.Session(self.cfg,self.worker.ready,remote=True,owner=42)
        session.pair = None
        session.project_command = service.commands({},self.worker,queue)
        return session

    def test_poll_handles_queue_and_more_approvals_during_review(self):
        started, release = threading.Event(), threading.Event()
        delivered = []
        chat = {"id":42, "type":"private"}
        def review(*args):
            started.set()
            if not release.wait(5):
                raise RuntimeError("poll blocked")
            return "private-report"

        def event(i, command, button=False):
            payload = {"from":{"id":42},"chat":chat,"date":int(time.time()),"text":command}
            if not button:
                return {"update_id":i, "message":payload}
            return {"update_id":i,"callback_query":{"id":str(i),"from":{"id":42},
                    "message":{"chat":chat,"message_id":1},"data":command}}

        first, second = "000000000001", "000000000002"
        def api_call(method, **kw):
            if method != "getUpdates":
                if method != "answerCallbackQuery":
                    self.assertEqual(kw["chat_id"],42)
                    delivered.append(kw["text"])
                return {"message_id":1}
            if kw["offset"] == 0:
                return [event(1,"/review codex one"), event(2,"/approve "+first,True),
                        event(3,"/approve "+first,True)]
            if kw["offset"] == 4:
                self.assertTrue(started.wait(3))
                self.assertEqual(kw["timeout"],2)
                return [event(4,"/queue"),event(5,"/review claude two"),
                        event(6,"/approve_"+second),event(7,"/job_"+second),
                        event(8,"/drop_"+second),event(9,"/status")]
            if kw["offset"] == 10:
                self.assertIn("Review Codex (1/1)", str(delivered))
                self.assertIn("Đã hủy /job_"+second, str(delivered))
                self.assertIn("Vị trí 2",str(delivered))
                release.set()
                self.wait(queue)
                return [event(10,"/history")]
            raise KeyboardInterrupt

        api = Mock()
        api.call.side_effect = api_call
        with patch("flow.review",side_effect=review) as ai, tasks.TaskQueue(self.log,self.worker) as queue:
            session = self.session(queue)
            try:
                with patch("flow.secrets.token_hex",side_effect=[first,second]), self.assertRaises(KeyboardInterrupt):
                    flow.poll(api,session,"THẬT",None,queue.submit,tasks=queue)
            finally:
                release.set()
        ai.assert_called_once()
        self.assertEqual(tasks.Ledger(self.log.path).offset(),11)
        self.assertIn("Codex ✓",str(delivered))
        self.assertNotIn("private-report", str(delivered))
        self.assertIn("Hoàn tất", self.log.show("job",first))
        self.assertIn("Đã hủy", self.log.show("job",second))
        self.assertIn("reports/review-test.txt", self.log.show("job",first))

    def test_frozen_scope_fifo_and_private_metadata(self):
        contents = []
        def review(name,credential,model,task,content,prior):
            contents.append(content.copy())
            return "private-report"
        with patch("flow.review",side_effect=review), tasks.TaskQueue(self.log,self.worker) as queue:
            with queue.cv:
                queue.submit(self.item(1))
                self.worker.content["file.py"] = "replacement"
                self.worker.scope = "scope-two"
                queue.submit(self.item(2))
                self.worker.content.clear()
            self.wait(queue)
            self.assertEqual(contents,[{"file.py":"private-data"},{"file.py":"replacement"}])
            self.assertIn("scope-one",flow.save_report.call_args_list[0].args[0])
            self.assertIn("scope-two",flow.save_report.call_args_list[1].args[0])
        data = self.log.path.read_bytes()
        for value in [b"private-key", b"private-data", b"private-task", b"private-report",b"file.py"]:
            self.assertNotIn(value, data)
        self.assertEqual(self.log.path.stat().st_mode & 0o777, 0o600)

    def test_running_cannot_cancel_and_foreign_user_denied(self):
        started, release = threading.Event(), threading.Event()
        def blocked(*args):
            started.set()
            release.wait(5)
            return "ok"
        with patch("flow.review",side_effect=blocked), tasks.TaskQueue(self.log,self.worker) as queue:
            session = self.session(queue)
            try:
                queue.submit(self.item(1))
                self.assertTrue(started.wait(3))
                queue.submit(self.item(2))
                self.assertIn("đã bắt đầu",queue.command("/drop "+self.item(1).key))
                for command in ["/queue","/history","/job "+self.item(1).key,"/drop "+self.item(2).key]:
                    message = {"date":int(time.time()),"text":command,"from":{"id":50},
                               "chat":{"id":50,"type":"private"}}
                    self.assertIsNone(session.receive(message,None,queue.submit))
                self.assertIn("Đang chờ",queue.command("/job "+self.item(2).key))
                self.assertIn("Đã hủy",queue.command("/drop "+self.item(2).key))
            finally:
                release.set()
            self.wait(queue)

    def test_restart_does_not_replay(self):
        self.log.add(self.item(1),True)
        self.log.start(self.item(1).key)
        self.log.add(self.item(2),True)
        with patch("flow.review") as ai, tasks.TaskQueue(tasks.Ledger(self.log.path),self.worker) as queue:
            self.assertEqual(queue.command("/history").count("Gián đoạn"),2)
            self.assertIn("Đã nhận tác vụ này",queue.submit(self.item(1)))
            self.assertEqual(queue.command("/queue"),"Hàng đợi trống.")
            ai.assert_not_called()

    def test_capacity_cancel_and_duplicate(self):
        self.worker.live = False
        with tasks.TaskQueue(self.log,self.worker) as queue:
            with queue.cv:
                for i in range(tasks.LIMIT):
                    self.assertIn("Vị trí",queue.submit(self.item(i)))
                self.assertIn("đủ 10",queue.submit(self.item(11)))
                queue.command("/drop "+self.item(0).key)
                self.assertIn("Đã nhận tác vụ này",queue.submit(self.item(0)))
                self.assertIn("Vị trí",queue.submit(self.item(11)))
            self.wait(queue)
            self.assertEqual(len(queue.drain()[0]),tasks.LIMIT)
            self.assertEqual(queue.command("/history").count("/job_"),10)

    def test_failed_partial_success_and_budget_at_execution(self):
        with patch("flow.review",side_effect=[RuntimeError("private"),"a",RuntimeError("private"),"ok","ok"]) as ai, \
                tasks.TaskQueue(self.log,self.worker) as queue:
            queue.submit(self.item(1))
            queue.submit(self.item(2, ("codex", "claude")))
            for i in (3,4,5):
                queue.submit(self.item(i))
            self.wait(queue)
            self.assertEqual(ai.call_count,5)
            for i,expected in enumerate(("Thất bại","Có kết quả một phần","Hoàn tất","Hoàn tất","Thất bại"),1):
                self.assertIn(expected,queue.command("/job_"+self.item(i).key))
            self.assertNotIn("private",str(queue.drain()))

    def test_background_failure_does_not_block_next_job(self):
        with patch("flow.review",side_effect=[Exception("private"),"ok"]),patch("tasks.print"), \
                tasks.TaskQueue(self.log,self.worker) as queue:
            queue.submit(self.item(1))
            queue.submit(self.item(2))
            self.wait(queue)
            replies,_ = queue.drain()
            self.assertNotIn("private", str(replies))
            self.assertIn("Thất bại",self.log.show("job",self.item(1).key))
            self.assertIn("Hoàn tất",self.log.show("job",self.item(2).key))

    def test_owner_isolation_and_invalid_query(self):
        with patch("service.BASE",self.home):
            one = service.ledger(dict(owner=42,bot_id=10))
            one.add(self.item(1),True)
            for owner,bot in [(43,10),(42,11)]:
                other = service.ledger(dict(owner=owner,bot_id=bot))
                self.assertIn("trống",other.show("queue"))
            self.assertIn("Dùng /job",one.show("job","' or 1=1"))
            self.assertIn("Đang chờ",one.show("queue"))

    def test_restart_checkpoint_and_network_error(self):
        self.log.checkpoint(17)
        api = Mock()
        api.call.side_effect = [TimeoutError(), KeyboardInterrupt()]
        with tasks.TaskQueue(self.log, self.worker) as queue, patch("flow.time.sleep"), \
                self.assertRaises(KeyboardInterrupt):
            flow.poll(api,self.session(queue),"THẬT",None,queue.submit,tasks=queue)
        self.assertEqual([c.kwargs["offset"] for c in api.call.call_args_list],[17,17])
        with patch("tasks.time.time",return_value=time.time()+86401):
            self.assertEqual(self.log.offset(),0)

    def test_coding_job_progress_and_artifact(self):
        self.worker.scope = "app · main.py"
        req = coding.Request("app",self.home,"a"*40,{"main.py":"source"})
        item = self.item(1)._replace(coding=req)
        results = []
        def execute(request, response, progress):
            progress("Chạy unittest trong Docker")
            results.append(queue.command("/queue"))
            return self.home/("b"*16),False
        with patch("coding.head",return_value=req.base), patch("coding.read_file",return_value="source"), \
                patch("coding.docker"),patch("service.providers.propose",return_value="edits"), \
                patch("coding.execute",side_effect=execute), tasks.TaskQueue(self.log,self.worker) as queue:
            queue.submit(item)
            self.wait(queue)
            detail = queue.command("/job_"+item.key)
            self.assertIn("Chạy unittest trong Docker",results[0])
            self.assertIn("app · Sửa",detail)
            self.assertIn("Thất bại",detail)
            self.assertIn("code diff "+"b"*16,detail)
            self.assertIn("a"*12,detail)
            self.assertNotIn("main.py",detail)


if __name__ == "__main__":
    unittest.main()
