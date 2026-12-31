"""Recovery tests use private scratch storage and never start host services."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock,patch

import coding
import deploy
import flow
import healthguard
import metering
import node
import operations
import ops
import providers
import recovery
import service
import sessions
import tasks


class OpsTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base=Path(tmp.name).resolve()
        self.usage=self.base/"usage.json"
        self.key="7"*12
        self.worker=service.DailyWorker(providers.Config(),{"codex":"fake","claude":"fake"},None,True)
        for ctx in (patch.object(deploy,"BASE",self.base),patch.object(service,"BUDGET",self.usage),
                    patch("builtins.print")):
            ctx.start()
            self.addCleanup(ctx.stop)

    def invoke(self,ai="codex",key=None,fn=None):
        return metering.invoke(self.worker,key or self.key,ai,"code",fn or (lambda:"ok"),project="demo")

    def test_old_daily_usage_and_month_transition(self):
        from datetime import date
        deploy.save_json(self.usage,dict(date=date.today().isoformat(),calls=2))
        ops.save(dict(monthly=3))
        self.invoke()
        with self.assertRaisesRegex(ValueError,"tháng"):
            self.invoke()
        self.assertEqual(metering.usage(self.usage)["month_calls"],3)
        with patch.object(metering,"date") as clk:
            clk.today.return_value=date(2040,1,1)
            self.assertEqual(metering.usage(self.usage)["month_calls"],0)

    def test_monthly_and_task_caps(self):
        ops.save(dict(task=1,month_vnd=400,rates={"codex":200}))
        self.invoke()
        with self.assertRaisesRegex(ValueError,"task"):
            self.invoke()
        self.invoke(key="1"*12)
        with self.assertRaisesRegex(ValueError,"VND/tháng"):
            self.invoke(key="2"*12)
        self.assertEqual(metering.usage(self.usage)["month_vnd"],400)

    def test_concurrent_cost_reservations(self):
        ops.save(dict(day_vnd=1000,rates={"codex":450}))
        def call(n):
            try:
                self.invoke(key=f"{n:012x}")
                return True
            except ValueError:
                return False
        with ThreadPoolExecutor(6) as pool:
            self.assertEqual(sum(pool.map(call,range(12))),2)
        data=metering.usage(self.usage)
        self.assertEqual((data["day_vnd"],data["calls"]),(900,2))
        self.assertIn("90%"," ".join(self.worker.alerts))

    def test_no_price_no_request(self):
        ops.save(dict(day_vnd=500,rates={"claude":100}))
        fn=Mock()
        with self.assertRaisesRegex(ValueError,"dự toán"):
            self.invoke(fn=fn)
        fn.assert_not_called()
        self.assertFalse(self.usage.exists())

    def test_telemetry_no_content(self):
        def fake():
            metering.tokens("deepseek",{"usage":{"prompt_tokens":20,"completion_tokens":10}})
            return "PRIVATE-RESULT"
        self.invoke("deepseek",fn=fake)
        self.invoke("gemini",fn=lambda:metering.tokens("gemini",{"usageMetadata":{"totalTokenCount":7}}))
        self.invoke("ollama",fn=lambda:metering.tokens("ollama",dict(eval_count=4,prompt_eval_count=1)))
        self.invoke()
        data=metering.usage(self.usage)
        self.assertEqual(data["projects"]["demo"]["tokens"],42)
        self.assertEqual(data["tasks"][self.key]["measured"],3)
        self.assertEqual(data["providers"]["codex"]["measured"],0)
        self.assertNotIn("PRIVATE",self.usage.read_text())
        self.assertEqual(self.usage.stat().st_mode&0o777,0o600)

    def test_cooldown_and_only_approved_fallback(self):
        with self.assertRaises(RuntimeError):
            self.invoke(fn=Mock(side_effect=RuntimeError("HTTP 429")))
        self.worker.content="demo"
        pending=flow.Pending(self.key,"review",0,flow.Plan("codex",("codex",)))
        with patch("flow.review",return_value="ok") as ai,patch("flow.save_report",return_value="/report"):
            self.worker.run(pending)
            ai.assert_not_called()
            self.worker.run(pending._replace(plan=flow.Plan("fallback",("codex","claude"))))
            self.assertEqual([c.args[0] for c in ai.call_args_list],["claude"])
        self.assertEqual(metering.usage(self.usage)["calls"],2)

    def test_context_and_timeout(self):
        ops.save(dict(code=1234,review=101))
        self.assertEqual(self.invoke(fn=lambda:metering.timeout()),1234)
        self.assertIsNone(metering.CURRENT.get())
        with patch("sessions.time.monotonic",side_effect=[0,5,14,18,21]):
            timer=sessions.Timer(10,10)
            self.assertTrue(timer.alive(False))
            self.assertTrue(timer.alive(True))
            self.assertTrue(timer.alive(True))
            self.assertFalse(timer.alive(False))
        job=dict(kind="batch",meta=dict(tasks=[{}]*6))
        self.assertLessEqual(node.deadline(job,dict(code=3600,review=3600,pause=3600,test=900)),86400)

    def test_plain_worker_timeout_and_notice(self):
        plain=flow.Worker(None,{},None,True)
        self.assertEqual(metering.invoke(plain,self.key,"codex","review",metering.timeout),180)
        ops.save(dict(task=1))
        self.invoke()
        self.assertEqual(metering.notice(self.worker.alerts),"100")
        with self.assertRaises(metering.BudgetError):
            self.invoke()
        self.assertEqual(metering.notice(self.worker.alerts),"blocked")

    def test_gate_disconnect_preserves_answer(self):
        cfg={}
        job=dict(id="8"*16,kind="review",ticket="9"*32,meta={})
        item=flow.Pending(job["id"],"review",0,flow.Plan("codex",("codex",)))
        ops.save(dict(recover=True))
        journal=recovery.cloud_start(self.base,cfg,job)
        journal.begin("review-codex","codex")
        journal.complete("review-codex","ok")
        client=Mock()
        client.call.side_effect=OSError()
        with patch("node.prepare",return_value=(self.worker,item)):
            self.assertEqual(node.step(client,cfg,self.base,lambda:cfg,job,journal),"uncertain")
        self.assertEqual(client.call.call_count,1)
        data=next(recovery.pending(self.base)).data
        self.assertNotIn("finish",data)
        self.assertEqual(data["answers"]["review-codex"]["result"],"ok")

    def test_invalid_input(self):
        for data in (dict(review=-5),dict(task=True),dict(vpn=1),dict(rates={"shell":3}),
                     dict(day_vnd=100),dict(code=99999),dict(cmd="bad")):
            with self.assertRaises(ValueError):
                ops.save(data)
        self.assertFalse((self.base/"ops.json").exists())

    def checkpoint(self):
        ops.save(dict(recover=True))
        repo=self.base/"repo"
        repo.mkdir()
        entry=coding.demo_repo(repo)
        entry["files"]=[entry.pop("file")]
        self.worker.resume_projects={"demo":entry}
        self.worker.content={"stats.py":(repo/"stats.py").read_text()}
        self.worker.scope="demo · test"
        pending=flow.Pending(self.key,"review",0,flow.Plan("codex",("codex",)))
        ledger=tasks.Ledger(self.base/"tasks-1-42.sqlite3")
        ledger.add(pending,True,"demo")
        ledger.start(self.key)
        recovery.local_start(ledger,self.worker,pending,"demo")
        return ledger

    def test_restart_after_answer_does_not_repeat(self):
        ledger=self.checkpoint()
        self.worker.journal.begin("review-codex","codex")
        self.worker.journal.complete("review-codex","already finished")
        del self.worker.journal
        with patch("flow.review") as ai,patch("flow.save_report",return_value="/report") as report, \
                tasks.TaskQueue(ledger,self.worker) as queue:
            with queue.cv:
                self.assertTrue(queue.cv.wait_for(lambda:not queue.pending and not queue.active,10))
            ai.assert_not_called()
            self.assertIn("already finished",report.call_args.args[0])
        self.assertFalse(list(recovery.pending(self.base)))
        self.assertIn("Hoàn tất",ledger.show("job",self.key))

    def test_inflight_requires_reconciliation(self):
        ledger=self.checkpoint()
        self.worker.journal.begin("review-codex","codex")
        with patch("flow.review") as ai,tasks.TaskQueue(ledger,self.worker) as queue:
            self.assertFalse(queue.pending)
            ai.assert_not_called()
        self.assertIn("Gián đoạn",ledger.show("job",self.key))

    def test_content_change_blocks_resume(self):
        ledger=self.checkpoint()
        (self.base/"repo/stats.py").write_text("x=2")
        with patch("flow.review") as ai,tasks.TaskQueue(ledger,self.worker):
            ai.assert_not_called()
        self.assertIn("Gián đoạn",ledger.show("job",self.key))

    def test_checkpoint_permissions_and_expiry(self):
        self.checkpoint()
        path=self.worker.journal.path
        self.assertEqual(path.stat().st_mode&0o777,0o600)
        self.assertNotIn("sum(xs)",path.read_text())
        with patch("recovery.time.time",return_value=time.time()+86401):
            self.assertFalse(list(recovery.pending(self.base)))
        self.assertFalse(path.exists())

    def test_irreversible_actions_never_replayed(self):
        ops.save(dict(recover=True))
        for kind in ("branch","publish"):
            cfg={"name":"worker"}
            job=dict(id="a"*16,kind=kind,ticket="b"*48,meta={})
            recovery.cloud_start(self.base,cfg,job)
            client=Mock()
            client.call.return_value=dict(ok=True,job=job)
            with patch("node.step") as run:
                node.reconcile(client,cfg,self.base,lambda:cfg)
                run.assert_not_called()
                self.assertEqual([c.args[0] for c in client.call.call_args_list],["recover","uncertain"])

    def test_replay_receipt_only(self):
        ops.save(dict(recover=True))
        job=dict(id="b"*16,ticket="c"*48,kind="publish")
        cfg={"name":"worker"}
        journal=recovery.cloud_start(self.base,cfg,job)
        journal.outgoing(dict(state="done",artifact="a"*16))
        client=Mock()
        client.call.side_effect=[OSError(),{"ok":True}]
        with self.assertRaises(OSError):
            node.reconcile(client,cfg,self.base,lambda:cfg)
        self.assertTrue(journal.path.exists())
        node.reconcile(client,cfg,self.base,lambda:cfg)
        self.assertFalse(journal.path.exists())
        self.assertEqual([c.args[0] for c in client.call.call_args_list],["finish","finish"])

    def test_budget_alarms(self):
        db=Mock()
        db.execute.return_value=[]
        for percent in (80,90,100):
            alarms=operations.conditions(db,{"budget":percent},time.time())
            self.assertIn(f"Hub · ngân sách đạt {percent}%",alarms)

    def test_docker_opt_in_and_cooldown(self):
        with patch("dependencies.local_engine",return_value=True), \
             patch("dependencies.check",return_value=Mock(ok=False)),patch("healthguard.run_tool") as run:
            healthguard.engine(self.base,False)
            run.assert_not_called()
            for _ in range(4):
                healthguard.engine(self.base,True)
            run.assert_called_once()

    def test_no_implicit_vpn_downgrade(self):
        with patch("vpn.verify_peer",side_effect=ValueError()),patch("healthguard.run_tool") as run, \
                patch("vpn.ts_status",return_value={"BackendState":"NeedsLogin"}):
            self.assertIn("đăng nhập",healthguard.network(self.base,{"mode":"tailscale"},True))
            run.assert_not_called()

    def test_restart_window(self):
        with patch("healthguard.time.time",return_value=1000):
            self.assertEqual([healthguard.permit(self.base,"node") for _ in range(4)],[True,True,True,False])
        with patch("healthguard.time.time",return_value=1700):
            self.assertTrue(healthguard.permit(self.base,"node"))

    def test_cli_demo_is_isolated(self):
        ops.main(["demo"])
        self.assertFalse(self.usage.exists())
