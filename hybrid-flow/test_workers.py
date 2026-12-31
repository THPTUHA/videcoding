"""Concurrent and cross-process tests. No production settings, Telegram or AI traffic."""
from contextlib import ExitStack
from pathlib import Path
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

import coding
import flow
import service
import tasks
from workers import Pool


class PoolTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.pool = Pool(self.base)
        self.cfg = flow.Config(allow="codex")
        self.worker = flow.Worker(self.cfg, {"codex":None}, "private source", False)

    def item(self, i, root=None):
        req = coding.Request("example",root,"a"*40,{"main.py":"private source"}) if root else None
        return flow.Pending(f"{i:012x}","secret request",time.monotonic()+300,
                            flow.Plan("codex",("codex",)),req)

    def queue(self, name="Mac", worker=None):
        return tasks.TaskQueue(tasks.Ledger(self.base/(name+".db")),worker or self.worker,name)

    def wait(self, queue):
        with queue.cv:
            self.assertTrue(queue.cv.wait_for(lambda: not queue.active and not queue.pending,5))

    def test_default_configuration_validation_and_persistence(self):
        self.assertEqual(self.pool.snapshot(),dict(active=[],limit=1))
        for invalid in [True,False,0,4,-1,1.5,"2",None]:
            with self.subTest(value=invalid), self.assertRaises(ValueError):
                self.pool.resize(invalid)
        self.pool.resize(2)
        self.assertEqual(Pool(self.base).limit(),2)
        self.pool.config.write_text("{")
        self.assertEqual(self.pool.limit(),1)

    def test_releasing_low_slot_after_downsize_does_not_admit_more(self):
        self.pool.resize(3)
        with ExitStack() as leases:
            first, second, third = [leases.enter_context(self.pool.claim([self.item(i)],"Mac")[2])
                                    for i in (1,2,3)]
            self.assertEqual(len(self.pool.snapshot()["active"]),3)
            self.pool.resize(1)
            first.close()
            second.close()
            self.assertIsNone(self.pool.claim([self.item(4)],"Telegram"))
            third.close()
            with self.pool.claim([self.item(4)],"Telegram")[2]:
                self.assertEqual(len(self.pool.snapshot()["active"]),1)
        self.assertFalse(self.pool.snapshot()["active"])

    def test_same_repo_alias_waits_unrelated_task_can_start(self):
        self.pool.resize(2)
        alias = self.base/"alias"
        alias.symlink_to(self.base, target_is_directory=True)
        started = threading.Event()
        completed = []
        def run(item):
            completed.append(item.key)
            started.set()
            return "ok"
        self.worker.run = run
        with self.queue("Telegram") as queue:
            with self.pool.claim([self.item(1,self.base)],"Mac")[2]:
                queue.submit(self.item(2,alias))
                queue.submit(self.item(3))
                self.assertTrue(started.wait(3))
                self.assertEqual(completed,[self.item(3).key])
                self.assertIn("Đang chờ",queue.command("/job "+self.item(2).key))
                self.assertIn("Mac",queue.command("/workers"))
            self.wait(queue)
        self.assertEqual(completed,[self.item(3).key,self.item(2).key])

    def test_two_queues_live_resize_and_cancel(self):
        started = {self.item(n).key:threading.Event() for n in (1,2,3)}
        release = threading.Event()
        def block(item):
            started[item.key].set()
            release.wait(5)
            return "ok"
        self.worker.run = block
        with self.queue("Telegram") as telegram, self.queue("Mac") as web:
            try:
                telegram.submit(self.item(1))
                self.assertTrue(started[self.item(1).key].wait(3))
                web.submit(self.item(2))
                self.assertFalse(started[self.item(2).key].wait(.1))
                web.pool.resize(2)
                self.assertTrue(started[self.item(2).key].wait(3))
                self.assertEqual({s["source"] for s in self.pool.snapshot()["active"]},{"Mac","Telegram"})
                web.submit(self.item(3))
                self.assertIn("Đã hủy",web.command("/drop "+self.item(3).key))
                self.assertIn("đã bắt đầu",telegram.command("/drop "+self.item(1).key))
            finally:
                release.set()
            self.wait(web)
            self.wait(telegram)
        self.assertFalse(started[self.item(3).key].is_set())
        self.assertEqual(self.pool.snapshot()["active"],[])

    def test_exclusive_queue_owner_and_deduplication(self):
        gate = threading.Event()
        entered = threading.Event()
        def block(item):
            entered.set()
            gate.wait(5)
            return "done"
        self.worker.run = Mock(side_effect=block)
        self.pool.resize(3)
        with self.queue() as q:
            try:
                q.submit(self.item(1))
                self.assertTrue(entered.wait(3))
                with self.assertRaises(BlockingIOError):
                    with self.queue():
                        self.fail("second scheduler for this ledger")
                self.assertIn("Đã nhận tác vụ này",q.submit(self.item(1)))
                self.assertIn("Đang chạy",q.command("/queue"))
                self.assertIsNone(self.pool.claim([self.item(1)],"Mac"))
            finally:
                gate.set()
            self.wait(q)
        self.worker.run.assert_called_once()

    def test_slot_recovered_after_process_crash(self):
        script = """
import os, sys
from pathlib import Path
from types import SimpleNamespace
from workers import Pool
pool = Pool(Path(sys.argv[1]))
lease = pool.claim([SimpleNamespace(key='abc123abc123',coding=None)],'Terminal')
print('ready' if lease else 'failed',flush=True)
sys.stdin.readline()
os._exit(19)
"""
        with subprocess.Popen([sys.executable,"-B","-c",script,str(self.base)],
                              cwd=Path(__file__).resolve().parent, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, text=True) as proc:
            try:
                self.assertEqual(proc.stdout.readline().strip(),"ready")
                self.assertIsNone(self.pool.claim([self.item(2)],"Mac"))
                self.assertEqual(self.pool.snapshot()["active"][0]["source"],"Terminal")
            finally:
                proc.communicate("\n",timeout=5)
        self.assertEqual(proc.returncode,19)
        with self.pool.claim([self.item(2)],"Mac")[2]:
            self.assertEqual(self.pool.snapshot()["active"][0]["source"],"Mac")

    def test_parallel_approvals_share_five_call_limit(self):
        self.pool.resize(3)
        worker = service.DailyWorker(self.cfg, {"codex":"fake"}, "private source", True)
        gate = threading.Barrier(3,timeout=4)
        calls = []
        def review(*args):
            calls.append(args)
            if len(calls)<=3:
                gate.wait()
            return "result"
        with patch("service.BUDGET",self.base/"usage.json"), patch("flow.review",side_effect=review), \
                patch("flow.save_report",return_value="review-example.txt"), patch("flow.print"), \
                self.queue("Mac",worker) as q:
            for i in range(8):
                q.submit(self.item(i))
            self.wait(q)
            self.assertEqual(len(calls),5)
            self.assertEqual(json.loads(service.BUDGET.read_text())["calls"],5)
            self.assertEqual(q.command("/history").count("Hoàn tất"),5)
            self.assertEqual(q.command("/history").count("Thất bại"),3)
        for path in self.pool.folder.iterdir():
            for secret in ["private source","secret request",str(self.base)]:
                self.assertNotIn(secret,path.read_text())

    def test_direct_busy_and_exception_release(self):
        self.worker.live = True
        self.worker.run = Mock(side_effect=RuntimeError("provider failed"))
        with self.pool.claim([self.item(1)],"Telegram")[2], self.assertRaises(ValueError):
            self.pool.direct(self.worker,self.item(2))
        self.worker.run.assert_not_called()
        with self.assertRaises(RuntimeError):
            self.pool.direct(self.worker,self.item(2))
        self.assertFalse(self.pool.snapshot()["active"])


if __name__ == "__main__":
    unittest.main()
